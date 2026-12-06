from dataclasses import replace
from uuid import UUID

from sqlalchemy import text

from citong.modules.authorization.models import ResourceRef
from citong.modules.evidence.repository import read_snapshot
from citong.modules.identity.authentication import AuthError
from citong.modules.inspections.repository import row
from citong.modules.reports.snapshot_contract import bind_t033_read
from citong.modules.reviews import conclusions, data, measurements, workbench
from citong.modules.state_contracts import ContractViolation


def authorize_review(service, conn, decision, review_id, *, export=False):
    auth = service.authorization
    facts = auth._facts(
        conn, (ResourceRef("expert_review", review_id),), decision.project.id, lock=True
    )[0]
    inputs = auth._lock_inputs(conn, decision.principal, decision.project)
    now = conn.execute(text("SELECT clock_timestamp()")).scalar_one()
    allowed = auth._evaluate(
        decision.principal, decision.project, facts, "review.read", inputs, now
    )
    workbench.allow_evidence(service.reviews, conn, allowed)
    if export:
        export_facts = replace(
            facts, classification="restricted", allowed_actions=frozenset({"evidence.export"})
        )
        auth._evaluate(
            decision.principal, decision.project, export_facts, "evidence.export", inputs, now
        )


def evidence(service, conn, project, snapshot_id):
    snap = read_snapshot(
        conn, schema=service.reviews.schema, project_id=project, snapshot_id=snapshot_id
    )
    try:
        bind_t033_read(project, snapshot_id, snap)
    except ContractViolation:
        raise AuthError("REPORT_EVIDENCE_UNAVAILABLE", 409) from None
    now = conn.execute(text("SELECT clock_timestamp()")).scalar_one()
    members = []
    for m in snap["files"]:
        cap, f = m["capture"], m["file"]
        if "report" not in cap["allowed_uses"] or not cap["retain_until"]:
            raise AuthError("AUTH_FORBIDDEN", 403)
        ok = conn.execute(
            text(
                f"SELECT EXISTS(SELECT 1 FROM {service.ns}.evidence_captures c "
                f"JOIN {service.ns}.storage_objects o ON o.project_id=c.project_id AND o.file_id=:f "
                "WHERE c.project_id=:p AND c.id=:c AND c.retain_until>:now AND c.privacy_state IN ('reviewed_clear','redacted') "
                "AND c.allowed_uses @> ARRAY['store','review','report'] AND o.state='registered' "
                "AND o.integrity_fault_code IS NULL AND o.sha256=:hash)"
            ),
            {
                "f": UUID(f["id"]),
                "p": project,
                "c": UUID(cap["id"]),
                "hash": f["sha256"],
                "now": now,
            },
        ).scalar_one()
        if not ok:
            raise AuthError("REPORT_EVIDENCE_UNAVAILABLE", 409)
        members.append(
            {
                "role": m["role"],
                "file_id": f["id"],
                "capture_id": cap["id"],
                "sha256": f["sha256"],
                "width": f.get("width"),
                "height": f.get("height"),
                "orientation": f.get("exif_orientation"),
            }
        )
    annotations = [
        {
            k: a["annotation"][k]
            for k in (
                "id",
                "annotation_id",
                "version",
                "working_image_id",
                "coordinate_space_id",
                "geometry",
                "label",
                "reason",
                "origin_kind",
                "author_account_id",
                "created_at",
            )
        }
        for a in snap["annotations"]
    ]
    return {
        "snapshot_id": str(snapshot_id),
        "manifest_sha256": snap["manifest_sha256"],
        "files": members,
        "annotations": annotations,
    }


def collect(service, conn, decision, review_id, version):
    project = decision.project.id
    authorize_review(service, conn, decision, review_id)
    review = data.current(service.reviews, conn, project, review_id, version=version)
    if review["version"] != review["current_version"]:
        raise AuthError("REVIEW_SOURCE_CHANGED", 409)
    decision_row = None
    if review["decision_id"]:
        decision_row = row(
            conn,
            f"SELECT id,review_version,outcome,opinion,reason,expert_account_id,expert_actor_id,created_at "
            f"FROM {service.ns}.expert_review_decisions WHERE project_id=:p AND review_id=:r AND id=:d",
            {"p": project, "r": review_id, "d": review["decision_id"]},
        )
        if decision_row is None:
            raise AuthError("REPORT_SOURCE_CHANGED", 409)
        decision_row = dict(decision_row)
    entries = []
    authors = {str(i) for i in review["excluded_actor_ids"]}
    if decision_row:
        authors.add(str(decision_row["expert_actor_id"]))
    seen = set()
    measurement_table = conn.scalar(
        text("SELECT to_regclass(:table)"), {"table": f"{service.ns}.review_measurements"}
    )
    for src in review["evidence"]["observations"]:
        identity, ov = UUID(src["observation_id"]), int(src["version"])
        if (identity, ov) in seen:
            continue
        seen.add((identity, ov))
        _, ref, obs, _ = workbench.source_context(
            service.reviews, conn, project, review_id, version, identity, ov
        )
        if (
            service.reviews.observations.observation(conn, project, identity)["current_version"]
            != ov
        ):
            raise AuthError("REVIEW_SOURCE_CHANGED", 409)
        original = UUID(ref["snapshot_id"])
        snap = evidence(service, conn, project, original)
        associated = conn.execute(
            text(
                f"SELECT DISTINCT ON(v.annotation_id) p.snapshot_id,v.annotation_id FROM {service.ns}.review_annotation_publications p "
                f"JOIN {service.ns}.evidence_annotation_versions v ON (v.project_id,v.id)=(p.project_id,p.annotation_version_id) "
                "WHERE p.project_id=:p AND p.review_id=:r AND p.review_version<=:rv AND p.observation_id=:o "
                "AND p.observation_version=:ov AND p.source_snapshot_id=:s ORDER BY v.annotation_id,v.version DESC"
            ),
            {"p": project, "r": review_id, "rv": version, "o": identity, "ov": ov, "s": original},
        ).all()
        marks = [evidence(service, conn, project, a.snapshot_id) for a in associated]
        records = []
        if measurement_table:
            rows = measurements.report_rows(
                service,
                conn,
                {
                    "p": project,
                    "r": review_id,
                    "rv": version,
                    "o": identity,
                    "ov": ov,
                    "src": original,
                },
            )
            records = [dict(measured) for measured in rows]
            if records:
                accounts = list({record["author_account_id"] for record in records})
                actors = conn.scalars(
                    text(
                        f"SELECT actor_subject_id FROM {service.ns}.accounts WHERE id=ANY(:accounts)"
                    ),
                    {"accounts": accounts},
                )
                authors.update(str(actor) for actor in actors)
            verify_measured_files(service, conn, project, snap, records)
        for frozen in [snap, *marks]:
            for ann in frozen["annotations"]:
                actor = conn.execute(
                    text(f"SELECT actor_subject_id FROM {service.ns}.accounts WHERE id=:a"),
                    {"a": UUID(ann["author_account_id"])},
                ).scalar_one()
                authors.add(str(actor))
        risk = conclusions.projection(
            service.reviews, conn, project, review_id, version, identity, ov
        )
        entries.append(
            {
                "observation_id": str(identity),
                "observation_version": str(ov),
                "point_id": ref["point_id"],
                "point_version": ref["point_version"],
                "description": obs["description"],
                "limitations": obs["limitations"],
                "observed_at": obs["observed_at"],
                "evidence": snap,
                "annotation_snapshots": marks,
                "risk": risk,
                **({"measurements": records} if records else {}),
            }
        )
    if not entries:
        raise AuthError("REPORT_EVIDENCE_UNAVAILABLE", 409)
    return data.public(
        {
            "review_id": review_id,
            "review_version": str(version),
            "state": review["state"],
            "professional_scope": review["professional_scope"],
            "evidence_fingerprint": review["evidence_fingerprint"],
            "contributors": sorted(authors),
            "decision": decision_row,
            "observations": entries,
            "execution_id": review["execution_id"],
            "component_id": review["component_id"],
        }
    )


def verify_measured_files(service, conn, project, evidence_snapshot, records):
    if not records:
        return
    originals = {str(f["file_id"]) for f in evidence_snapshot["files"]}
    source_files = set()
    for record in records:
        m = record["result"]
        if (
            str(record["source_snapshot_id"]) != str(evidence_snapshot["snapshot_id"])
            or m["original_file_id"] not in originals
        ):
            raise AuthError("REPORT_EVIDENCE_UNAVAILABLE", 409)
        source_files.add((m["original_file_id"], m["working_file_id"], m["working_sha256"]))
    for original, working, sha in source_files:
        available = conn.scalar(
            text(
                f"SELECT EXISTS(SELECT 1 FROM {service.ns}.storage_objects w JOIN {service.ns}.storage_objects o "
                "ON (o.project_id,o.upload_id)=(w.project_id,w.upload_id) WHERE w.project_id=:p "
                "AND o.file_id=:original AND o.representation='original' AND w.file_id=:working "
                "AND w.representation='normalized' AND w.state='registered' AND w.integrity_fault_code IS NULL AND w.sha256=:sha)"
            ),
            {
                "p": project,
                "original": UUID(original),
                "working": UUID(working),
                "sha": sha,
            },
        )
        if not available:
            raise AuthError("REPORT_EVIDENCE_UNAVAILABLE", 409)


def check_readable(service, conn, decision, source, *, export=False):
    project = decision.project.id
    authorize_review(service, conn, decision, UUID(source["review_id"]), export=export)
    for obs in source["observations"]:
        for stored in [obs["evidence"], *obs["annotation_snapshots"]]:
            current = evidence(service, conn, project, UUID(stored["snapshot_id"]))
            if current["manifest_sha256"] != stored["manifest_sha256"]:
                raise AuthError("REPORT_EVIDENCE_UNAVAILABLE", 409)
        verify_measured_files(service, conn, project, obs["evidence"], obs.get("measurements", []))
