import hashlib
from dataclasses import replace
from uuid import UUID

from sqlalchemy import text

from citong.modules.authorization.models import ResourceRef
from citong.modules.conditions import data as conditions
from citong.modules.evidence.repository import read_snapshot
from citong.modules.evidence.working_images import snapshot_preview
from citong.modules.identity.authentication import AuthError
from citong.modules.inspections.repository import get_execution
from citong.modules.reviews import data


def allow_evidence(service, conn, decision, action="evidence.read"):
    auth = service.authorization
    inputs = auth._lock_inputs(conn, decision.principal, decision.project)
    now = conn.execute(text("SELECT clock_timestamp()")).scalar_one()
    restricted = replace(
        decision.resource, classification="restricted", allowed_actions=frozenset({action})
    )
    return auth._evaluate(decision.principal, decision.project, restricted, action, inputs, now)


def source_context(service, conn, project, review_id, review_version, observation, version):
    review = data.current(service, conn, project, review_id, version=review_version)
    matches = [
        r
        for r in review["evidence"]["observations"]
        if r["observation_id"] == str(observation) and int(r["version"]) == version
    ]
    if not matches or any(r != matches[0] for r in matches):
        raise AuthError("RESOURCE_UNAVAILABLE", 404)
    ref = matches[0]
    record = service.observations.observation(conn, project, observation, version=version)
    execution = get_execution(conn, service.ns, project, record["execution_id"])
    public = service.observations.public(conn, record, execution)
    if any(
        public[field] != ref[field]
        for field in ("execution_id", "snapshot_id", "manifest_sha256", "point_id", "point_version")
    ):
        raise AuthError("REVIEW_SOURCE_CHANGED", 409)
    conditions.evidence(
        service.conditions,
        conn,
        project,
        {"observation_id": observation, "observation_version": version},
    )
    snapshot = read_snapshot(
        conn, schema=service.schema, project_id=project, snapshot_id=record["evidence_snapshot_id"]
    )
    return review, ref, public, snapshot


def source(service, token, project, review_id, review_version, observation, version, limit, cursor):
    if not 1 <= limit <= 100:
        raise AuthError("REQUEST_VALIDATION_FAILED", 422)
    auth = service.authorization
    with auth.resources(
        token, project, "review.read", (ResourceRef("expert_review", review_id),)
    ) as (conn, decisions):
        current = decisions[0]
        allow_evidence(service, conn, current)
        review, ref, public, snapshot = source_context(
            service, conn, project, review_id, review_version, observation, version
        )
        images = {}
        for member in snapshot["files"]:
            if member["role"] != "preview":
                continue
            stored = snapshot_preview(conn, service.ns, project, member)
            file = member["file"]
            images[file["id"]] = {
                "file_id": file["id"],
                "original_file_id": member["capture"]["original_file_id"],
                "capture_id": member["capture"]["id"],
                "coordinate_space_id": str(stored["coordinate_space_id"]),
                "sha256": file["sha256"],
                "width": file["width"],
                "height": file["height"],
            }
        scope = UUID(
            bytes=hashlib.sha256(
                "|".join(
                    map(
                        str,
                        (
                            project,
                            current.principal.account_id,
                            review_id,
                            review_version,
                            observation,
                            version,
                            ref["snapshot_id"],
                            "review-candidates-v1",
                        ),
                    )
                ).encode()
            ).digest()[:16]
        )
        after = auth._decode_cursor(cursor, scope) if cursor else UUID(int=0)
        values = {
            "p": project,
            "o": observation,
            "v": version,
            "after": after,
            "limit": limit + 1,
            "fingerprint": review["evidence_fingerprint"],
            "review": review_id,
        }
        restrict = ""
        if review["kind"] == "condition":
            restrict = " AND c.id=ANY(:allowed)"
            values["allowed"] = [UUID(item["id"]) for item in review["evidence"]["candidates"]]
        candidates = (
            conn.execute(
                text(
                    f"SELECT c.* FROM {service.ns}.observation_candidates c WHERE c.project_id=:p AND c.observation_id=:o "
                    "AND c.observation_version=:v AND c.id>:after AND c.created_at <= "
                    f"(SELECT min(v.created_at) FROM {service.ns}.expert_review_versions v WHERE v.project_id=:p AND v.review_id=:review AND v.evidence_fingerprint=:fingerprint)"
                    + restrict
                    + " ORDER BY c.id LIMIT :limit"
                ),
                values,
            )
            .mappings()
            .all()
        )
        items = []
        for c in candidates[:limit]:
            region = None
            if c["working_image_id"] is not None:
                image = images.get(str(c["working_image_id"]))
                if (
                    not image
                    or str(c["evidence_snapshot_id"]) != ref["snapshot_id"]
                    or str(c["coordinate_space_id"]) != image["coordinate_space_id"]
                ):
                    raise AuthError("REVIEW_SOURCE_CHANGED", 409)
                region = {
                    "working_image_id": c["working_image_id"],
                    "coordinate_space_id": c["coordinate_space_id"],
                    **{field: float(c[field]) for field in ("x1", "y1", "x2", "y2")},
                }
            items.append(
                {
                    "candidate_id": c["id"],
                    **{
                        key: c[key]
                        for key in ("candidate_key", "origin_kind", "label_hint", "reason")
                    },
                    "region": region,
                }
            )
        allow_evidence(service, conn, current)
        return {
            "review_id": review_id,
            "review_version": str(review_version),
            "evidence_fingerprint": review["evidence_fingerprint"],
            "observation": public,
            "working_images": list(images.values()),
            "candidates": items,
            "next_cursor": auth._encode_cursor(candidates[limit - 1]["id"], scope)
            if len(candidates) > limit
            else None,
        }
