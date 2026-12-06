import hashlib
from uuid import UUID, uuid4

from sqlalchemy import text

from citong.modules.authorization.models import ResourceRef
from citong.modules.identity.authentication import AuthError
from citong.modules.inspections.repository import lock_domain, row
from citong.modules.reviews import data

SUMMARY = (
    "project_id",
    "review_id",
    "version",
    "state",
    "kind",
    "execution_id",
    "component_id",
    "expert_account_id",
    "expert_actor_id",
    "professional_scope",
    "evidence_fingerprint",
    "decision_id",
    "created_at",
)
DETAIL = (
    "submitted_version",
    "inspection_version",
    "predecessor_review_id",
    "predecessor_version",
    "predecessor_decision_id",
    "operation_id",
    "changed_by_account_id",
    "changed_by_actor_id",
    "reason",
    "valid_from",
    "valid_until",
    "condition_command",
)
DECISION = (
    "id",
    "project_id",
    "review_id",
    "review_version",
    "operation_id",
    "outcome",
    "opinion",
    "reason",
    "missing_items",
    "expert_account_id",
    "expert_actor_id",
    "professional_scope",
    "evidence_fingerprint",
    "created_at",
)


def detail(item):
    result = {key: item[key] for key in (*SUMMARY, *DETAIL)}
    result["sources"] = [
        {
            "observation_id": source["observation_id"],
            "observation_version": source["version"],
            **{
                key: source[key]
                for key in (
                    "execution_id",
                    "snapshot_id",
                    "manifest_sha256",
                    "point_id",
                    "point_version",
                )
            },
        }
        for source in item["evidence"]["observations"]
    ]
    return data.public(result)


def read(service, token, project, identity, *, version=None, decision_id=None):
    with service.authorization.resources(
        token, project, "review.read", (ResourceRef("expert_review", identity),)
    ) as (connection, _):
        if decision_id is not None:
            result = row(
                connection,
                f"SELECT * FROM {service.ns}.expert_review_decisions WHERE project_id=:p AND review_id=:r AND id=:id",
                {"p": project, "r": identity, "id": decision_id},
            )
            if result is None:
                raise AuthError("RESOURCE_UNAVAILABLE", 404)
            return data.public({key: result[key] for key in DECISION})
        item = data.current(service, connection, project, identity, version=version)
        return detail(item)


def observation_history(
    service, token, project_id, execution_id, observation_id, version, *, limit=50, cursor=None
):
    if not 1 <= limit <= 100:
        raise AuthError("REQUEST_VALIDATION_FAILED", 422)
    auth = service.authorization
    with auth.resources(
        token, project_id, "task.read", (ResourceRef("inspection", execution_id),)
    ) as (connection, authorization):
        principal, project = authorization[0].principal, authorization[0].project
        lock_domain(connection, project_id)
        source = service.observations.observation(
            connection, project_id, observation_id, version=version
        )
        if source["execution_id"] != execution_id:
            raise AuthError("RESOURCE_UNAVAILABLE", 404)
        data.available(service, connection)
        snapshot = row(
            connection,
            f"SELECT manifest_sha256 FROM {service.ns}.evidence_snapshots WHERE project_id=:p AND id=:id",
            {"p": project_id, "id": source["evidence_snapshot_id"]},
        )
        scope = "|".join(
            map(
                str,
                (
                    principal.account_id,
                    project_id,
                    execution_id,
                    observation_id,
                    version,
                    source["evidence_snapshot_id"],
                    "T055-observation-review-history-v1",
                ),
            )
        )
        cursor_key = UUID(bytes=hashlib.sha256(scope.encode("ascii")).digest()[:16])
        after = auth._decode_cursor(cursor, cursor_key) if cursor else UUID(int=0)
        candidates = []
        if snapshot:
            candidates = (
                connection.execute(
                    text(
                        f"SELECT d.* FROM {service.ns}.expert_review_decisions d "
                        f"JOIN {service.ns}.expert_reviews r ON (r.project_id,r.id)=(d.project_id,d.review_id) "
                        f"JOIN {service.ns}.expert_review_versions v ON (v.project_id,v.review_id,v.version)=(d.project_id,d.review_id,d.review_version) "
                        "WHERE r.project_id=:p AND r.kind='inspection' AND r.execution_id=:e AND d.id>:after "
                        "AND EXISTS(SELECT 1 FROM jsonb_array_elements(v.evidence->'observations') x "
                        "WHERE x->>'observation_id'=:observation AND x->>'version'=:version "
                        "AND x->>'execution_id'=:execution AND x->>'snapshot_id'=:snapshot "
                        "AND x->>'manifest_sha256'=:manifest AND x->>'point_id'=:point "
                        "AND x->>'point_version'=:point_version) ORDER BY d.id FOR SHARE OF r,v,d"
                    ),
                    {
                        "p": project_id,
                        "e": execution_id,
                        "after": after,
                        "observation": str(observation_id),
                        "version": str(version),
                        "execution": str(execution_id),
                        "snapshot": str(source["evidence_snapshot_id"]),
                        "manifest": snapshot["manifest_sha256"],
                        "point": str(source["asset_id"]),
                        "point_version": str(source["asset_version"]),
                    },
                )
                .mappings()
                .all()
            )
        inputs = auth._lock_inputs(connection, principal, project)
        visible, decisions = [], []
        adapter = auth.adapters["expert_review"]
        for item in candidates:
            facts = adapter.resolve(connection, item["review_id"], lock=True)
            now = connection.execute(text("SELECT clock_timestamp()")).scalar_one()
            try:
                decision = auth._evaluate(principal, project, facts, "review.read", inputs, now)
            except AuthError as exc:
                if exc.status in {403, 404}:
                    continue
                raise
            historic = data.current(
                service, connection, project_id, item["review_id"], version=item["review_version"]
            )
            current = data.current(service, connection, project_id, item["review_id"])
            visible.append(
                {
                    "review": detail(historic),
                    "decision": data.public({key: item[key] for key in DECISION}),
                    "current_review_version": str(current["version"]),
                    "current_review_state": current["state"],
                }
            )
            decisions.append(decision)
            if len(visible) > limit:
                break
        final_inputs = auth._lock_inputs(connection, principal, project)
        now = connection.execute(text("SELECT clock_timestamp()")).scalar_one()
        for decision in decisions:
            auth._evaluate(principal, project, decision.resource, "review.read", final_inputs, now)
        auth._event(
            connection,
            uuid4(),
            principal.account_id,
            project_id,
            "review.read",
            "allow",
            "ALLOWED",
            decisions=tuple(decisions),
        )
        return {
            "items": visible[:limit],
            "next_cursor": auth._encode_cursor(
                UUID(visible[limit - 1]["decision"]["id"]), cursor_key
            )
            if len(visible) > limit
            else None,
            "evaluated_at": now,
        }


def listing(service, token, project_id, *, limit=50, cursor=None):
    if not 1 <= limit <= 100:
        raise AuthError("REQUEST_VALIDATION_FAILED", 422)
    auth = service.authorization
    with service.auth.transaction() as connection:
        identity = service.auth.locked_identity(connection, token)
        principal = auth._principal(connection, identity.account_id)
        project = auth._project(connection, principal, project_id)
        inputs = auth._lock_inputs(connection, principal, project)
        cursor_key = UUID(
            bytes=hashlib.sha256(
                principal.account_id.bytes + project_id.bytes + b"T055-review"
            ).digest()[:16]
        )
        after = auth._decode_cursor(cursor, cursor_key) if cursor else UUID(int=0)
        lock_domain(connection, project_id)
        adapter = auth.adapters["expert_review"]
        candidates = [
            (
                adapter.resolve(connection, value, lock=True),
                data.current(service, connection, project_id, value),
            )
            for value in adapter.list_ids(connection, project_id)
            if value.int > after.int
        ]
        now = service.auth.recheck_locked_identity(connection, identity)
        visible, decisions = [], []
        for facts, item in candidates:
            try:
                decision = auth._evaluate(principal, project, facts, "review.read", inputs, now)
            except AuthError as exc:
                if exc.status in {403, 404}:
                    continue
                raise
            visible.append(item)
            decisions.append(decision)
            if len(visible) > limit:
                break
        auth._event(
            connection,
            uuid4(),
            principal.account_id,
            project_id,
            "review.read",
            "allow",
            "ALLOWED",
            decisions=tuple(decisions),
        )
        return {
            "items": data.public([{key: item[key] for key in SUMMARY} for item in visible[:limit]]),
            "next_cursor": auth._encode_cursor(visible[limit - 1]["review_id"], cursor_key)
            if len(visible) > limit
            else None,
            "evaluated_at": now,
        }
