import hashlib
from contextlib import contextmanager
from datetime import UTC

from sqlalchemy import text

from citong.modules.assets.commands import canonical
from citong.modules.authorization.models import ResourceFacts, ResourceRef
from citong.modules.identity.authentication import AuthError


def record_coverage(service, connection, project, decision_id, source, statements):
    if source.get("kind") != "inspection":
        raise AuthError("REVIEW_SOURCE_CHANGED", 409)
    if not connection.scalar(
        text("SELECT to_regclass(:table)"),
        {"table": service.ns + ".inspection_coverage_statements"},
    ):
        raise AuthError("REVIEW_UNAVAILABLE", 503)
    points = {str(ref["point_id"]) for ref in source["observations"]}
    for statement in statements:
        if str(statement.point_id) not in points:
            raise AuthError("REVIEW_SOURCE_CHANGED", 409)
        service.insert(
            connection,
            "inspection_coverage_statements",
            {
                "project_id": project,
                "decision_id": decision_id,
                "point_id": statement.point_id,
                "execution_id": source["execution_id"],
                "submission_version": int(source["submitted_version"]),
                "coverage": statement.coverage,
                "basis": statement.basis,
            },
        )


def cohort_sql(ns):
    return text(f"""
        SELECT e.id AS execution_id, p.plan_id,p.version AS plan_version,p.due_at,p.name AS plan_name,
               item.asset_id AS point_id,item.asset_version AS point_version, a.name AS point_name,a.source_kind,
               v.state AS execution_state,s.execution_version AS submission_version,s.snapshot_id,
               coalesce(photos.usable,false) AS usable_evidence,
               coalesce(cov.covered,0) AS covered,coalesce(cov.limited,0) AS limited
        FROM {ns}.inspection_executions e JOIN {ns}.inspection_plan_versions p
          ON (p.project_id,p.plan_id,p.version)=(e.project_id,e.plan_id,e.plan_version)
        JOIN {ns}.inspection_plan_points item ON (item.project_id,item.plan_id,item.plan_version)=(p.project_id,p.plan_id,p.version)
        JOIN {ns}.heritage_asset_versions a ON (a.project_id,a.asset_id,a.version)=(item.project_id,item.asset_id,item.asset_version)
        JOIN {ns}.inspection_execution_versions v ON (v.project_id,v.execution_id,v.version)=(e.project_id,e.id,e.current_version)
        LEFT JOIN LATERAL (
          SELECT sub.* FROM {ns}.inspection_submission_items sub
          WHERE sub.project_id=e.project_id AND sub.execution_id=e.id AND sub.point_id=item.asset_id
          ORDER BY sub.execution_version DESC LIMIT 1
        ) s ON true
        LEFT JOIN LATERAL (
          SELECT count(DISTINCT sf.role)=3 AND bool_and(coalesce(o.state='registered',false) AND o.integrity_fault_code IS NULL
              AND f.byte_state='storage_confirmed' AND f.source_kind<>'generated_fixture'
              AND (cap.retain_until IS NULL OR cap.retain_until>:at)
              AND cap.allowed_uses @> ARRAY['store','review'] AND cap.privacy_state IN ('reviewed_clear','redacted')) AS usable
          FROM {ns}.evidence_snapshot_files sf
          JOIN {ns}.evidence_files f ON (f.project_id,f.id)=(sf.project_id,sf.file_id)
          JOIN {ns}.evidence_captures cap ON (cap.project_id,cap.id)=(sf.project_id,sf.capture_id)
          LEFT JOIN {ns}.storage_objects o ON (o.project_id,o.file_id)=(sf.project_id,sf.file_id) AND o.representation='original'
          WHERE (sf.project_id,sf.snapshot_id)=(s.project_id,s.snapshot_id) AND sf.role IN ('overall','context','detail')
        ) photos ON s.snapshot_id IS NOT NULL
        LEFT JOIN LATERAL (
          SELECT count(*) FILTER(WHERE c.coverage='covered') AS covered,count(*) FILTER(WHERE c.coverage='limited') AS limited
          FROM {ns}.inspection_coverage_statements c JOIN {ns}.expert_review_decisions d ON (d.project_id,d.id)=(c.project_id,c.decision_id)
          JOIN {ns}.expert_reviews r ON (r.project_id,r.id)=(d.project_id,d.review_id)
          JOIN {ns}.expert_review_versions rv ON (rv.project_id,rv.review_id,rv.version)=(r.project_id,r.id,r.current_version)
          WHERE (c.project_id,c.execution_id,c.submission_version,c.point_id)=(s.project_id,s.execution_id,s.execution_version,s.point_id)
            AND rv.decision_id=c.decision_id AND rv.state IN ('confirmed','corrected','false_positive')
        ) cov ON s.snapshot_id IS NOT NULL
        WHERE p.project_id=:p AND p.due_at>=:start AND p.due_at<:end
        ORDER BY p.due_at,p.plan_id,p.version,item.asset_id
    """)


def classification(row):
    if row["source_kind"] == "design_fixture":
        return False, None, "demonstration_point"
    if row["submission_version"] is None:
        return (
            True,
            False,
            "cancelled_after_freeze" if row["execution_state"] == "cancelled" else "not_submitted",
        )
    if row["execution_state"] == "needs_supplement":
        return True, False, "supplement_requested"
    if not row["usable_evidence"]:
        return True, False, "evidence_ineligible"
    if row["limited"] and row["covered"]:
        return True, None, "conflicting_coverage"
    if row["limited"]:
        return True, False, "limited_coverage"
    if row["covered"]:
        return True, True, "confirmed_coverage"
    return True, None, "coverage_not_assessed"


def review_workload(work, db, project, rows, visible):
    execution_ids = {r["execution_id"] for r in rows} - {
        r["execution_id"] for r in rows if not r["included"]
    }
    reviews = []
    if execution_ids:
        result = db.execute(
            text(f"""
                SELECT r.id AS review_id,r.execution_id,v.version AS review_version,v.state
                FROM {work.ns}.expert_reviews r
                JOIN {work.ns}.expert_review_versions v
                  ON (v.project_id,v.review_id,v.version) = (r.project_id,r.id,r.current_version)
                WHERE r.project_id=:project AND r.execution_id=ANY(CAST(:executions AS uuid[]))
                ORDER BY r.id
            """),
            {"project": project, "executions": sorted(execution_ids)},
        ).mappings()
        for r in result:
            if visible({"resource_kind": "expert_review", "resource_id": r["review_id"]}):
                reviews.append({key: str(value) for key, value in r.items()})
    return {
        "rows": reviews,
        "pending": sum(r["state"] in ("assigned", "in_review") for r in reviews),
    }


def overdue_unsubmitted(row, included, at):
    return (
        included
        and row["submission_version"] is None
        and row["execution_state"] != "cancelled"
        and row["due_at"] < at
    )


@contextmanager
def statistics_window(work, token, project, start, end):
    if start.tzinfo is None or end.tzinfo is None or start >= end:
        raise AuthError("REQUEST_VALIDATION_FAILED", 422)
    start, end = start.astimezone(UTC), end.astimezone(UTC)
    with work.context(token, project) as (db, params, at, visible):
        auth = work.authorization
        principal = auth._principal(db, params["a"])
        membership = auth._project(db, principal, project)
        facts = ResourceFacts(
            ResourceRef("project", project), project, 1, frozenset({"statistics.read"}), "metadata"
        )
        auth._evaluate(
            principal,
            membership,
            facts,
            "statistics.read",
            auth._lock_inputs(db, principal, membership),
            at,
        )
        simulated = db.scalar(
            text(
                f"SELECT EXISTS(SELECT 1 FROM {work.ns}.project_source_metadata WHERE project_id=:p AND classification='simulated')"
            ),
            params,
        )
        yield db, params | {"start": start, "end": end, "at": at}, at, visible, bool(simulated)


def inspection_statistics(work, token, project, start, end):
    with statistics_window(work, token, project, start, end) as (
        db,
        params,
        at,
        visible,
        simulated,
    ):
        if not db.scalar(
            text("SELECT to_regclass(:table)"),
            {"table": work.ns + ".inspection_coverage_statements"},
        ):
            raise AuthError("AUTHORIZATION_RESOURCE_UNAVAILABLE", 503)
        rows = []
        if not simulated:
            for r in db.execute(cohort_sql(work.ns), params).mappings():
                if not visible({"resource_kind": "inspection", "resource_id": r["execution_id"]}):
                    continue
                included, coverage, reason = classification(r)
                rows.append(
                    {
                        "plan_id": str(r["plan_id"]),
                        "plan_version": str(r["plan_version"]),
                        "plan_name": r["plan_name"],
                        "execution_id": str(r["execution_id"]),
                        "point_id": str(r["point_id"]),
                        "point_version": str(r["point_version"]),
                        "point_name": r["point_name"],
                        "due_at": r["due_at"].astimezone(UTC).isoformat(),
                        "execution_state": r["execution_state"],
                        "included": included,
                        "submitted": r["submission_version"] is not None,
                        "overdue_unsubmitted": overdue_unsubmitted(r, included, at),
                        "coverage": coverage,
                        "reason": reason,
                    }
                )
        included = [r for r in rows if r["included"]]
        assessed = sum(r["coverage"] is True for r in included)
        unresolved = sum(r["coverage"] is None for r in included)
        result = {
            "project_id": str(project),
            "window_start": params["start"].isoformat(),
            "window_end": params["end"].isoformat(),
            "as_of": at.astimezone(UTC).isoformat(),
            "query_version": "T093-inspection-reviews-v2",
            "denominator": len(included),
            "numerator": assessed if included and not unresolved else None,
            "submitted": sum(r["submitted"] for r in included),
            "confirmed": assessed,
            "unassessed": unresolved,
            "excluded": {
                "demonstration_project": bool(simulated),
                "demonstration_points": len(rows) - len(included),
            },
            "rows": rows,
            "review_workload": review_workload(work, db, project, rows, visible),
        }
        return result | {"digest": hashlib.sha256(canonical(result)).hexdigest()}
