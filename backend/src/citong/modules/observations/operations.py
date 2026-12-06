import hmac
import json

from sqlalchemy import text

from citong.modules.assets.commands import canonical
from citong.modules.authorization.models import CommandLookup
from citong.modules.identity.authentication import AuthError
from citong.modules.inspections.repository import identities, lock_domain, row
from citong.modules.observations.commands import ACTIONS


class ObservationPolicy:
    def __init__(self, service, kind):
        self.service, self.kind, self.ns = service, kind, service.ns
        self.action = ACTIONS[kind]
        self.key = hmac.digest(service.auth.rate_key, b"citong-observation-command-v1", "sha256")
        self.commitment = hmac.digest(self.key, b"citong-observation-material-v1", "sha256").hex()

    def identity_accounts(self, connection, project, target, request, account):
        values = identities(connection, self.ns, project, request.execution_id, execution=True)
        if request.kind == "request_supplement" and self.service.return_reader is not None:
            values = (
                *values,
                *self.service.return_reader.identity_accounts(
                    connection, project, request.execution_id
                ),
            )
        return tuple(sorted(set(values), key=str))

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
            f"SELECT id,state FROM {self.ns}.observation_operations WHERE project_id=:p AND account_id=:a AND actor_subject_id=:s AND key_digest=:k FOR UPDATE",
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

    def operation(self, connection, lookup):
        value = row(
            connection,
            f"SELECT * FROM {self.ns}.observation_operations WHERE project_id=:p AND id=:id AND account_id=:a AND actor_subject_id=:s FOR UPDATE",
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
        self.service.current(connection, decisions[0], lookup.scope.target.id)
        self.operation(connection, lookup)

    def ready(self, connection):
        connection.execute(
            text(
                f"INSERT INTO {self.ns}.observation_command_key_identity(id,material_commitment) VALUES(true,:v) ON CONFLICT(id) DO NOTHING"
            ),
            {"v": self.commitment},
        )
        actual = connection.execute(
            text(
                f"SELECT material_commitment FROM {self.ns}.observation_command_key_identity WHERE id FOR SHARE"
            )
        ).scalar_one()
        if not hmac.compare_digest(actual, self.commitment):
            raise AuthError("INSPECTION_CONFIGURATION_UNAVAILABLE", 503)

    def finish(self, connection, operation, result, event):
        connection.execute(
            text(
                f"UPDATE {self.ns}.observation_operations SET state='succeeded',result=CAST(:r AS jsonb),committed_event_id=:e WHERE id=:id AND state='in_progress'"
            ),
            {"id": operation, "r": json.dumps(result, ensure_ascii=False), "e": event},
        )
