import hashlib
import re
from contextlib import contextmanager
from uuid import UUID

from sqlalchemy import text

from citong.modules.assets.commands import canonical
from citong.modules.authorization.models import ResourceRef
from citong.modules.evidence.repository import append_annotation, create_snapshot
from citong.modules.evidence.working_images import snapshot_preview
from citong.modules.identity.authentication import AuthError
from citong.modules.inspections.repository import row
from citong.modules.observations.models import Author, VersionConflict
from citong.modules.reviews import data, workbench


@contextmanager
def context(service, token, project, review_id, review_version, observation, version, original):
    auth = service.authorization
    ref = ResourceRef("expert_review", review_id)
    with auth.resources(token, project, "review.read", (ref,)) as (conn, decisions):
        workbench.allow_evidence(service, conn, decisions[0])
        review, source, _, snapshot = workbench.source_context(
            service, conn, project, review_id, review_version, observation, version
        )
        original_member = next(
            (
                m
                for m in snapshot["files"]
                if m["file"]["id"] == str(original)
                and m["capture"]["original_file_id"] == str(original)
            ),
            None,
        )
        if original_member is None:
            raise AuthError("RESOURCE_UNAVAILABLE", 404)
        working = conn.execute(
            text(
                f"SELECT to_jsonb(f) FROM {service.ns}.storage_objects o "
                f"JOIN {service.ns}.storage_objects w ON (w.project_id,w.upload_id)=(o.project_id,o.upload_id) "
                f"JOIN {service.ns}.evidence_files f ON (f.project_id,f.id)=(w.project_id,w.file_id) "
                "WHERE o.project_id=:p AND o.file_id=:f AND o.representation='original' "
                "AND w.representation='normalized' AND w.state='registered'"
            ),
            {"p": project, "f": original},
        ).scalar_one_or_none()
        if working is None:
            raise AuthError("OBSERVATION_EVIDENCE_UNAVAILABLE", 409)
        capture = original_member["capture"]
        stored = snapshot_preview(conn, service.ns, project, {"file": working, "capture": capture})
        spec = stored["transform_spec"]
        image = {
            "original_file_id": original,
            "capture_id": UUID(capture["id"]),
            "file_id": UUID(working["id"]),
            "coordinate_space_id": stored["coordinate_space_id"],
            "sha256": working["sha256"],
            "width": spec["working_width"],
            "height": spec["working_height"],
            "raw_width": spec["raw_width"],
            "raw_height": spec["raw_height"],
            "orientation": spec["orientation"],
        }
        params = {
            "p": project,
            "r": review_id,
            "rv": review_version,
            "o": observation,
            "ov": version,
            "src": UUID(source["snapshot_id"]),
            "f": original,
            "work": image["file_id"],
        }
        yield conn, decisions[0], review, params, image, original_member["role"]
        workbench.allow_evidence(service, conn, decisions[0])
        snapshot_preview(conn, service.ns, project, {"file": working, "capture": capture})


def versions(ns):
    return (
        f"WITH visible AS (SELECT sa.annotation_version_id,sa.snapshot_id FROM {ns}.evidence_snapshot_annotations sa "
        "WHERE sa.project_id=:p AND sa.snapshot_id=:src UNION ALL "
        f"SELECT a.annotation_version_id,a.snapshot_id FROM {ns}.review_annotation_publications a "
        "WHERE a.project_id=:p AND a.review_id=:r AND a.review_version<=:rv AND a.observation_id=:o "
        "AND a.observation_version=:ov AND a.source_snapshot_id=:src AND a.original_file_id=:f) "
        "SELECT av.annotation_id,av.version::text AS version,av.id AS annotation_version_id,visible.snapshot_id,"
        "s.manifest_sha256,av.coordinate_space_id,av.working_image_id,av.geometry,av.origin_kind,av.label,"
        "av.reason,av.author_account_id,av.created_at FROM visible "
        f"JOIN {ns}.evidence_annotation_versions av ON av.project_id=:p AND av.id=visible.annotation_version_id "
        f"JOIN {ns}.evidence_snapshots s ON s.project_id=:p AND s.id=visible.snapshot_id "
        "WHERE av.working_image_id=:work "
    )


def exact(service, conn, params, annotation, version):
    value = row(
        conn,
        versions(service.ns) + "AND av.annotation_id=:id AND av.version=:v",
        params | {"id": annotation, "v": version},
    )
    if value is None:
        raise AuthError("RESOURCE_UNAVAILABLE", 404)
    return value


def read(service, scope, *, annotation=None, version=None, limit=50, cursor=None):
    with context(service, *scope) as (conn, decision, _, params, image, _):
        if annotation is not None:
            return exact(service, conn, params, annotation, version)
        cursor_scope = UUID(
            bytes=hashlib.sha256(
                canonical(
                    [str(v) for v in (*scope[1:], decision.principal.account_id)]
                    + ["annotations-v1"]
                )
            ).digest()[:16]
        )
        after = (
            service.authorization._decode_cursor(cursor, cursor_scope) if cursor else UUID(int=0)
        )
        records = (
            conn.execute(
                text(
                    "SELECT DISTINCT ON (q.annotation_id) q.* FROM ("
                    + versions(service.ns)
                    + "AND av.annotation_id>:after) q ORDER BY q.annotation_id,q.version::bigint DESC LIMIT :limit"
                ),
                params | {"after": after, "limit": limit + 1},
            )
            .mappings()
            .all()
        )
        return {
            "source_snapshot_id": params["src"],
            "image": image,
            "items": records[:limit],
            "next_cursor": service.authorization._encode_cursor(
                records[limit - 1]["annotation_id"], cursor_scope
            )
            if len(records) > limit
            else None,
        }


def writer(service, conn, decision, review):
    if decision.resource.version != review["version"] or review["state"] != "in_review":
        raise AuthError("REVIEW_STATE_CONFLICT", 409)
    if (decision.principal.account_id, decision.principal.actor_subject_id) != (
        review["expert_account_id"],
        review["expert_actor_id"],
    ):
        raise AuthError("AUTH_FORBIDDEN", 403)
    auth = service.authorization
    quals, appointments, grants = auth._lock_inputs(conn, decision.principal, decision.project)
    exact_grants = [
        g for g in grants if g["kind"] != "assignment" or g["id"] == review["review_assignment_id"]
    ]
    now = conn.execute(text("SELECT clock_timestamp()")).scalar_one()
    if not review["valid_from"] <= now < review["valid_until"]:
        raise AuthError("AUTH_FORBIDDEN", 403)
    auth._evaluate(
        decision.principal,
        decision.project,
        decision.resource,
        "review.decide",
        (quals, appointments, exact_grants),
        now,
    )


def save(service, scope, command, key):
    if not isinstance(key, str) or not re.fullmatch(r"[!-~]{8,128}", key):
        raise AuthError("REQUEST_VALIDATION_FAILED", 422)
    with context(service, *scope) as (conn, decision, review, params, image, original_role):
        writer(service, conn, decision, review)
        data.read_source(service, conn, review)
        if (command.working_image_id, command.coordinate_space_id, command.source_snapshot_id) != (
            image["file_id"],
            image["coordinate_space_id"],
            params["src"],
        ):
            raise AuthError("REVIEW_SOURCE_CHANGED", 409)
        account = decision.principal.account_id
        key_digest = hashlib.sha256(key.encode("ascii")).hexdigest()
        request_digest = hashlib.sha256(
            canonical([[str(v) for v in scope[1:]], command.model_dump(mode="json")])
        ).hexdigest()
        old = row(
            conn,
            f"SELECT p.request_digest,v.annotation_id,v.version FROM {service.ns}.review_annotation_publications p "
            f"JOIN {service.ns}.evidence_annotation_versions v ON (v.project_id,v.id)=(p.project_id,p.annotation_version_id) "
            "WHERE p.project_id=:p AND p.account_id=:a AND p.key_digest=:k",
            {"p": params["p"], "a": account, "k": key_digest},
        )
        if old:
            if old["request_digest"] != request_digest:
                raise AuthError("REVIEW_IDEMPOTENCY_CONFLICT", 409)
            return exact(service, conn, params, old["annotation_id"], old["version"])
        previous = int(command.expected_version) if command.expected_version else None
        if command.annotation_id:
            exact(service, conn, params, command.annotation_id, previous)
        geometry = command.geometry.model_dump(mode="json")
        if not conn.execute(
            text(f"SELECT {service.ns}.ct_evidence_geometry_valid(CAST(:g AS jsonb))"),
            {"g": canonical(geometry).decode()},
        ).scalar_one():
            raise AuthError("REQUEST_VALIDATION_FAILED", 422)
        author = Author(
            account, decision.project.membership_id, decision.project.authorization_version
        )
        try:
            annotation = append_annotation(
                conn,
                schema=service.schema,
                project_id=params["p"],
                author=author,
                working_image_id=image["file_id"],
                coordinate_space_id=image["coordinate_space_id"],
                geometry=geometry,
                label=command.label,
                reason=command.reason,
                annotation_id=command.annotation_id,
                expected_version=previous,
            )
        except VersionConflict:
            raise AuthError("RESOURCE_VERSION_CONFLICT", 409) from None
        snapshot = create_snapshot(
            conn,
            schema=service.schema,
            project_id=params["p"],
            author=author,
            files=[
                (params["f"], image["capture_id"], original_role),
                (image["file_id"], image["capture_id"], "preview"),
            ],
            annotation_version_ids=[annotation["id"]],
            reason=command.reason,
        )
        conn.execute(
            text(
                f"INSERT INTO {service.ns}.review_annotation_publications(project_id,review_id,review_version,"
                "observation_id,observation_version,source_snapshot_id,original_file_id,annotation_version_id,snapshot_id,"
                "account_id,key_digest,request_digest) VALUES(:p,:r,:rv,:o,:ov,:src,:f,:av,:snapshot,:a,:k,:digest)"
            ),
            params
            | {
                "av": annotation["id"],
                "snapshot": snapshot,
                "a": account,
                "k": key_digest,
                "digest": request_digest,
            },
        )
        writer(service, conn, decision, review)
        return exact(service, conn, params, annotation["annotation_id"], annotation["version"])
