import hmac
import json
from uuid import uuid4

from sqlalchemy import text

from citong.modules.assets.commands import canonical
from citong.modules.authorization.models import CommandLookup
from citong.modules.identity.authentication import AuthError
from citong.modules.inspections.commands import ACTIONS, InspectionOperation
from citong.modules.inspections.repository import identities, lock_domain, row


class InspectionCommandPolicy:
    def __init__(self, service, kind):
        self.service = service
        self.ns = service.ns
        self.kind = kind
        self.action = ACTIONS[kind]
        self.key = hmac.digest(service.auth.rate_key, b"citong-inspection-command-key-v1", "sha256")
        self.commitment = hmac.digest(self.key, b"citong-inspection-material-v1", "sha256").hex()

    def identity_accounts(self, connection, project, target, request, account):
        if not isinstance(request, InspectionOperation) or request.kind != self.kind:
            raise AuthError("REQUEST_VALIDATION_FAILED", 422)
        values = (
            ()
            if self.kind == "create"
            else identities(
                connection,
                self.ns,
                project,
                request.target_id,
                execution=self.kind in {"assign", "cancel", "submit"},
            )
        )
        proposed = getattr(request.command, "assignee_account_id", None)
        return tuple(sorted({*values, *((proposed,) if proposed else ())}, key=str))

    def digest(self, scope, request):
        value = canonical(
            {
                "project": str(scope.project_id),
                "actor": str(scope.actor_subject_id),
                "account": str(scope.account_id),
            }
        )
        return hmac.digest(
            self.key,
            b"citong-inspection-intent-v1\0" + value + b"\0" + request.key.encode("ascii"),
            "sha256",
        ).hex()

    def lock_scope_and_lookup(self, connection, scope, request):
        if not isinstance(request, InspectionOperation) or request.kind != self.kind:
            raise AuthError("REQUEST_VALIDATION_FAILED", 422)
        lock_domain(connection, scope.project_id)
        operation = row(
            connection,
            f"SELECT id,state FROM {self.ns}.inspection_operations WHERE project_id=:p AND account_id=:a AND actor_subject_id=:s AND key_digest=:k FOR UPDATE",
            {
                "p": scope.project_id,
                "a": scope.account_id,
                "s": scope.actor_subject_id,
                "k": self.digest(scope, request),
            },
        )
        return CommandLookup(
            scope,
            (scope.target,),
            operation["id"] if operation else None,
            operation["state"] if operation else "new",
        )

    def check_result_visibility(self, connection, lookup, decisions):
        self.operation(connection, lookup)
        if self.kind == "submit":
            self.service.submit_visibility(connection, decisions[0], lookup.scope.target.id)

    def operation(self, connection, lookup):
        s = lookup.scope
        item = row(
            connection,
            f"SELECT * FROM {self.ns}.inspection_operations WHERE project_id=:p AND id=:id AND account_id=:a AND actor_subject_id=:s FOR UPDATE",
            {
                "p": s.project_id,
                "id": lookup.operation_id,
                "a": s.account_id,
                "s": s.actor_subject_id,
            },
        )
        if not item:
            raise AuthError("RESOURCE_UNAVAILABLE", 404)
        return item

    def ready(self, connection):
        connection.execute(
            text(
                f"INSERT INTO {self.ns}.inspection_command_key_identity(id,material_commitment) VALUES(true,:v) ON CONFLICT(id) DO NOTHING"
            ),
            {"v": self.commitment},
        )
        actual = connection.execute(
            text(
                f"SELECT material_commitment FROM {self.ns}.inspection_command_key_identity WHERE id FOR SHARE"
            )
        ).scalar_one()
        if not hmac.compare_digest(actual, self.commitment):
            raise AuthError("INSPECTION_CONFIGURATION_UNAVAILABLE", 503)

    def begin(self, connection, authorized, request):
        s = authorized.lookup.scope
        identity = uuid4()
        connection.execute(
            text(
                f"INSERT INTO {self.ns}.inspection_operations(id,project_id,account_id,actor_subject_id,command_kind,target_id,key_digest,request_fingerprint) VALUES(:id,:p,:a,:s,:kind,:target,:key,:fp)"
            ),
            {
                "id": identity,
                "p": s.project_id,
                "a": s.account_id,
                "s": s.actor_subject_id,
                "kind": self.kind,
                "target": request.target_id,
                "key": self.digest(s, request),
                "fp": request.fingerprint,
            },
        )
        return identity

    def finish(self, connection, operation, result, event):
        connection.execute(
            text(
                f"UPDATE {self.ns}.inspection_operations SET state='succeeded',result=CAST(:r AS jsonb),committed_event_id=:e WHERE id=:id AND state='in_progress'"
            ),
            {"id": operation, "r": json.dumps(result, ensure_ascii=False), "e": event},
        )
