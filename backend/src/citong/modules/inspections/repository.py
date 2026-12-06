import hashlib
from datetime import datetime
from uuid import UUID

from sqlalchemy import text

from citong.modules.identity.authentication import AuthError


def row(connection, sql, values):
    return connection.execute(text(sql), values).mappings().one_or_none()


def lock_domain(connection, project):
    for domain in (b"citong-inspection-project-v1", b"citong-asset-project-v1"):
        value = int.from_bytes(
            hashlib.sha256(domain + project.bytes).digest()[:8], "big", signed=True
        )
        connection.execute(text("SELECT pg_advisory_xact_lock(:id)"), {"id": value})


def get_plan(connection, ns, project, identity, *, version=None, lock=False):
    head = row(
        connection,
        f"SELECT * FROM {ns}.inspection_plans WHERE project_id=:p AND id=:id"
        + (" FOR UPDATE" if lock else ""),
        {"p": project, "id": identity},
    )
    if not head:
        raise AuthError("RESOURCE_UNAVAILABLE", 404)
    revision = row(
        connection,
        f"SELECT * FROM {ns}.inspection_plan_versions WHERE project_id=:p AND plan_id=:id AND version=:v",
        {"p": project, "id": identity, "v": version or head["current_version"]},
    )
    if not revision:
        raise AuthError("RESOURCE_UNAVAILABLE", 404)
    points = (
        connection.execute(
            text(
                f"SELECT asset_id,asset_version FROM {ns}.inspection_plan_points WHERE project_id=:p AND plan_id=:id AND plan_version=:v ORDER BY position"
            ),
            {"p": project, "id": identity, "v": revision["version"]},
        )
        .mappings()
        .all()
    )
    return {**head, **revision, "points": [dict(r) for r in points]}


def get_execution(connection, ns, project, identity, *, version=None, lock=False):
    head = row(
        connection,
        f"SELECT * FROM {ns}.inspection_executions WHERE project_id=:p AND id=:id"
        + (" FOR UPDATE" if lock else ""),
        {"p": project, "id": identity},
    )
    if not head:
        raise AuthError("RESOURCE_UNAVAILABLE", 404)
    revision = row(
        connection,
        f"SELECT * FROM {ns}.inspection_execution_versions WHERE project_id=:p AND execution_id=:id AND version=:v",
        {"p": project, "id": identity, "v": version or head["current_version"]},
    )
    if not revision:
        raise AuthError("RESOURCE_UNAVAILABLE", 404)
    plan = get_plan(connection, ns, project, head["plan_id"], version=head["plan_version"])
    return {
        **head,
        **revision,
        "responsible_account_id": plan["responsible_account_id"],
        "responsible_actor_id": plan["responsible_actor_id"],
        "due_at": plan["due_at"],
        "points": plan["points"],
    }


def identities(connection, ns, project, identity, *, execution=False):
    try:
        item = (get_execution if execution else get_plan)(connection, ns, project, identity)
    except AuthError:
        return ()
    return (item["responsible_account_id"], item["assignee_account_id"])


def json_value(value):
    if isinstance(value, UUID):
        return str(value)
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, (list, tuple)):
        return [json_value(v) for v in value]
    if isinstance(value, dict):
        return {
            k: str(v)
            if k
            in {
                "version",
                "asset_version",
                "plan_version",
                "current_version",
                "creating_transaction",
                "changed_by_authorization_version",
            }
            and v is not None
            else json_value(v)
            for k, v in value.items()
        }
    return value


def public(item):
    excluded = {
        "current_version",
        "creating_transaction",
        "assignment_grant_id",
        "access_grant_id",
        "changed_by_authorization_status",
    }
    return json_value({k: v for k, v in item.items() if k not in excluded})
