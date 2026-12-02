"""Project permission persistence, called only after T036's authorization checks.

The caller supplies an open transaction. No method in this module validates the
caller's authority to grant roles or performs a professional sign-off.
"""

from uuid import UUID

from sqlalchemy import text
from sqlalchemy.engine import Connection

from citong.infrastructure.database import TEST_SCHEMA
from citong.modules.identity.models import (
    ActiveRoleBinding,
    AuthorizationSnapshot,
    AuthorizationVersionConflict,
    ExplicitAction,
    MembershipStatus,
    ProjectRole,
)


def _schema(schema: str) -> str:
    if schema != "citong" and not TEST_SCHEMA.fullmatch(schema):
        raise ValueError("permission_schema_not_allowed")
    return '"' + schema + '"'


def active_role_bindings(
    connection: Connection, *, schema: str, project_id: UUID, account_id: UUID
) -> list[ActiveRoleBinding]:
    rows = connection.execute(
        text(
            f"SELECT project_id,membership_id,account_id,actor_subject_id,subject_kind,"
            f"identity_state,authorization_version,role_code,explicit_actions,policy_version FROM {_schema(schema)}."
            "active_project_role_bindings WHERE project_id=:project AND account_id=:account "
            "ORDER BY role_code"
        ),
        {"project": project_id, "account": account_id},
    ).mappings()
    return [
        ActiveRoleBinding(
            **dict(
                row,
                role_code=ProjectRole(row["role_code"]),
                explicit_actions=tuple(ExplicitAction(value) for value in row["explicit_actions"]),
            )
        )
        for row in rows
    ]


def persist_authorization_change(
    connection: Connection,
    *,
    schema: str,
    project_id: UUID,
    membership_id: UUID,
    expected_version: int,
    status: MembershipStatus,
    role_codes: tuple[ProjectRole, ...],
    explicit_actions: tuple[ExplicitAction, ...],
    changed_by_account_id: UUID,
    reason: str,
) -> AuthorizationSnapshot:
    """Atomically claim the expected version, then add its immutable snapshot.

    Both statements MUST commit in the caller's single transaction. PostgreSQL's
    deferred current-version FK rejects a partial update even if the caller errs.
    """
    if expected_version < 1 or not reason.strip():
        raise ValueError("expected_version_and_change_reason_required")
    namespace = _schema(schema)
    row = connection.execute(
        text(
            f"UPDATE {namespace}.project_memberships SET authorization_version=authorization_version+1,"
            " status=:status WHERE project_id=:project AND id=:member AND authorization_version=:expected "
            "RETURNING account_id,authorization_version"
        ),
        {
            "status": str(status),
            "project": project_id,
            "member": membership_id,
            "expected": expected_version,
        },
    ).one_or_none()
    if row is None:
        raise AuthorizationVersionConflict("membership_version_conflict_or_unavailable")
    connection.execute(
        text(
            f"INSERT INTO {namespace}.membership_authorization_versions "
            "(project_id,membership_id,version,account_id,status_snapshot,role_codes,"
            "explicit_actions,changed_by_account_id,reason) "
            "VALUES (:project,:member,:version,:account,:status,:roles,:actions,:actor,:reason)"
        ),
        {
            "project": project_id,
            "member": membership_id,
            "version": row.authorization_version,
            "account": row.account_id,
            "status": str(status),
            "roles": list(map(str, role_codes)),
            "actions": list(map(str, explicit_actions)),
            "actor": changed_by_account_id,
            "reason": reason,
        },
    )
    return AuthorizationSnapshot(
        project_id,
        membership_id,
        row.account_id,
        row.authorization_version,
        status,
        role_codes,
        explicit_actions,
    )
