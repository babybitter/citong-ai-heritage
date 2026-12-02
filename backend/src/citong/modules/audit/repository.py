"""Caller-owned transactions for append; read queries require current authorization scopes."""

import base64
import hashlib
import hmac
import json
from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from sqlalchemy import text

from citong.modules.audit.models import BusinessEvent
from citong.modules.identity.authentication import AuthError
from citong.modules.identity.repository import _schema


@dataclass(frozen=True)
class StoredEvent:
    event_id: UUID
    occurred_at: datetime
    event: BusinessEvent
    schema_version: str = "T039-v1"

    def public(self):
        return {
            "event_id": self.event_id,
            "schema_version": self.schema_version,
            "occurred_at": self.occurred_at,
            **self.event.model_dump(),
        }


def append_business_event(connection, event: BusinessEvent, *, schema: str) -> StoredEvent:
    """No commit, rollback, logging of payload, or network IO here.

    Authorization and business state changes MUST already use this connection.
    This function verifies retained references, not the actor's current authority.
    """
    if not connection.in_transaction() or not isinstance(event, BusinessEvent):
        raise ValueError("audit_requires_caller_transaction_and_validated_event")
    event = BusinessEvent.model_validate_json(event.model_dump_json())
    ns = _schema(schema)
    for ref in event.evidence_snapshot_refs:
        found = connection.execute(
            text(
                f"SELECT 1 FROM {ns}.evidence_snapshots WHERE project_id=:project AND id=:id AND manifest_sha256=:sha"
            ),
            {"project": event.project_id, "id": ref.snapshot_id, "sha": ref.manifest_sha256},
        ).first()
        if found is None:
            raise ValueError("audit_snapshot_reference_unavailable")
    for reference in event.authorization_context_refs.input_record_ids:
        found = connection.execute(
            text(
                f"SELECT id FROM {ns}.professional_qualifications WHERE id=:id AND actor_subject_id=:actor "
                f"UNION ALL SELECT id FROM {ns}.project_appointments WHERE id=:id AND project_id=:project AND actor_subject_id=:actor "
                f"UNION ALL SELECT id FROM {ns}.resource_authorizations WHERE id=:id AND project_id=:project "
                "AND (kind='data_use' OR account_id=:account)"
            ),
            {
                "id": reference,
                "actor": event.actor_subject_id,
                "project": event.project_id,
                "account": event.actor_account_id,
            },
        ).first()
        if found is None:
            raise ValueError("audit_authorization_reference_unavailable")
    columns = (
        "project_id",
        "actor_subject_id",
        "actor_account_id",
        "event_type",
        "request_id",
        "correlation_id",
        "operation_id",
        "run_id",
        "attempt_id",
        "causation_event_id",
        "object_id",
        "outcome",
    )
    values = {name: getattr(event, name) for name in columns}
    values["payload"] = event.model_dump_json()
    row = connection.execute(
        text(
            f"INSERT INTO {ns}.business_audit_events ({','.join(columns)},payload) "
            f"VALUES ({','.join(':' + name for name in columns)},CAST(:payload AS jsonb)) "
            "RETURNING event_id,occurred_at"
        ),
        values,
    ).one()
    return StoredEvent(row.event_id, row.occurred_at, event)


class AuditReader:
    def __init__(self, authorization):
        self.authorization = authorization
        self.auth = authorization.auth
        self.ns = authorization.ns

    def _cursor(self, after, context):
        value = after.bytes
        signed = json.dumps(context, sort_keys=True, separators=(",", ":")).encode()
        signature = hmac.digest(
            self.auth.rate_key,
            b"citong-audit-cursor-v1\0" + hashlib.sha256(signed).digest() + value,
            "sha256",
        )
        return base64.urlsafe_b64encode(value + signature).decode()

    def _after(self, cursor, context):
        if cursor is None:
            return UUID(int=0)
        try:
            raw = base64.b64decode(cursor, altchars=b"-_", validate=True)
            if len(raw) != 48:
                raise ValueError
            after = UUID(bytes=raw[:16])
            if not hmac.compare_digest(cursor, self._cursor(after, context)):
                raise ValueError
            return after
        except (ValueError, UnicodeError, TypeError):
            raise AuthError("REQUEST_VALIDATION_FAILED", 422) from None

    def _page(
        self,
        connection,
        context,
        *,
        limit,
        cursor,
        project_id=None,
        own_subject_id=None,
        platform=False,
        filters=None,
    ):
        if type(limit) is not int or not 1 <= limit <= 100:
            raise AuthError("REQUEST_VALIDATION_FAILED", 422)
        filters = filters or {}
        if any(
            k not in {"correlation_id", "operation_id", "run_id"} or not isinstance(v, UUID)
            for k, v in filters.items()
        ):
            raise AuthError("REQUEST_VALIDATION_FAILED", 422)
        context = {**context, "filters": {k: str(v) for k, v in filters.items()}}
        after = self._after(cursor, context)
        values = {"after": after, "limit": limit + 1, "project": project_id, "own": own_subject_id}
        clauses = ["event_id>:after"]
        if platform:
            clauses.extend(["project_id IS NULL", "event_type='platform.security.denied'"])
        else:
            clauses.append("project_id=:project")
            if own_subject_id is not None:
                clauses.append("actor_subject_id=:own")
        for key, value in filters.items():
            clauses.append(f"{key}=:{key}")
            values[key] = value
        rows = (
            connection.execute(
                text(
                    f"SELECT event_id,occurred_at,payload FROM {self.ns}.business_audit_events "
                    f"WHERE {' AND '.join(clauses)} ORDER BY event_id LIMIT :limit"
                ),
                values,
            )
            .mappings()
            .all()
        )
        items = [
            StoredEvent(
                row["event_id"],
                row["occurred_at"],
                BusinessEvent.model_validate_json(json.dumps(row["payload"])),
            ).public()
            for row in rows[:limit]
        ]
        return {
            "items": items,
            "next_cursor": self._cursor(rows[limit - 1]["event_id"], context)
            if len(rows) > limit
            else None,
            "evaluated_at": connection.execute(text("SELECT clock_timestamp()"))
            .scalar_one()
            .isoformat(),
        }

    def project_page(self, token, project_id, *, request_id, limit=50, cursor=None, filters=None):
        with self.authorization.audit_read_scope(token, project_id, request_id=request_id) as (
            connection,
            scope,
        ):
            context = {
                "account": str(scope.principal.account_id),
                "project": str(project_id),
                "own": str(scope.own_subject_id),
                "authorization_version": str(scope.project.authorization_version),
                "policy": scope.policy_version,
            }
            return self._page(
                connection,
                context,
                limit=limit,
                cursor=cursor,
                project_id=project_id,
                own_subject_id=scope.own_subject_id,
                filters=filters,
            )

    def platform_page(self, token, *, request_id, limit=50, cursor=None, filters=None):
        with self.auth.transaction() as connection:
            identity = self.auth.locked_identity(connection, token, admin=True)
            self.auth.recheck_locked_identity(connection, identity)
            context = {
                "account": str(identity.account_id),
                "platform": True,
                "security_version": str(identity.security_version),
            }
            # Existing security event records the read, never copies a project event/body.
            connection.execute(
                text(
                    f"INSERT INTO {self.ns}.authorization_events(request_id,actor_account_id,action,outcome,reason_code) "
                    "VALUES (:request,:actor,'audit.read','allow','ALLOWED')"
                ),
                {"request": request_id, "actor": identity.account_id},
            )
            result = self._page(
                connection, context, limit=limit, cursor=cursor, platform=True, filters=filters
            )
            self.auth.recheck_locked_identity(connection, identity)
            return result
