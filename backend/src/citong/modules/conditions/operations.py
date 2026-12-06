import hmac
import json

from sqlalchemy import text

from citong.modules.assets.commands import canonical
from citong.modules.authorization.models import CommandLookup, ResourceRef
from citong.modules.conditions.commands import ACTIONS
from citong.modules.identity.authentication import AuthError
from citong.modules.inspections.repository import identities, lock_domain, row


class Policy:
    def __init__(self, service, kind):
        self.service, self.kind, self.ns = service, kind, service.ns
        self.action = ACTIONS[kind]
        self.key = hmac.digest(service.auth.rate_key, b"citong-condition-command-v1", "sha256")
        self.commitment = hmac.digest(self.key, b"citong-condition-material-v1", "sha256").hex()

    def identity_accounts(self, connection, project, target, request, account):
        if request.kind == "candidate":
            return identities(connection, self.ns, project, request.execution_id, execution=True)
        reader = self.service.authority_reader
        return (
            reader.identity_accounts(connection, project, request.command.component_id)
            if reader and request.kind != "create"
            else ()
        )

    def digest(self, scope, request):
        value = canonical(
            {
                "project": str(scope.project_id),
                "actor": str(scope.actor_subject_id),
                "account": str(scope.account_id),
            }
        )
        return hmac.digest(self.key, value + b"\0" + request.key.encode("ascii"), "sha256").hex()

    def lock_scope_and_lookup(self, connection, scope, request):
        lock_domain(connection, scope.project_id)
        operation = row(
            connection,
            f"SELECT id,state FROM {self.ns}.condition_operations WHERE project_id=:p AND account_id=:a AND actor_subject_id=:s AND key_digest=:k FOR UPDATE",
            {
                "p": scope.project_id,
                "a": scope.account_id,
                "s": scope.actor_subject_id,
                "k": self.digest(scope, request),
            },
        )
        ref = (
            ResourceRef("inspection", request.execution_id)
            if request.kind == "candidate"
            else ResourceRef("condition_scope", request.command.component_id)
        )
        return CommandLookup(
            scope,
            (ref,),
            operation["id"] if operation else None,
            operation["state"] if operation else "new",
        )

    def operation(self, connection, lookup):
        value = row(
            connection,
            f"SELECT * FROM {self.ns}.condition_operations WHERE project_id=:p AND id=:id AND account_id=:a AND actor_subject_id=:s FOR UPDATE",
            {
                "p": lookup.scope.project_id,
                "id": lookup.operation_id,
                "a": lookup.scope.account_id,
                "s": lookup.scope.actor_subject_id,
            },
        )
        if value is None:
            raise AuthError("RESOURCE_UNAVAILABLE", 404)
        return value

    def check_result_visibility(self, connection, lookup, decisions):
        value = self.operation(connection, lookup)
        if value["command_kind"] == "candidate":
            self.service.observations.current(connection, decisions[0], lookup.scope.target.id)

    def ready(self, connection):
        connection.execute(
            text(
                f"INSERT INTO {self.ns}.condition_command_key_identity(id,material_commitment) VALUES(true,:v) ON CONFLICT(id) DO NOTHING"
            ),
            {"v": self.commitment},
        )
        actual = connection.execute(
            text(
                f"SELECT material_commitment FROM {self.ns}.condition_command_key_identity WHERE id FOR SHARE"
            )
        ).scalar_one()
        if not hmac.compare_digest(actual, self.commitment):
            raise AuthError("CONDITION_CONFIGURATION_UNAVAILABLE", 503)

    def finish(self, connection, operation, result, event):
        connection.execute(
            text(
                f"UPDATE {self.ns}.condition_operations SET state='succeeded',result=CAST(:r AS jsonb),committed_event_id=:e WHERE id=:id AND state='in_progress'"
            ),
            {"id": operation, "r": json.dumps(result, ensure_ascii=False), "e": event},
        )
