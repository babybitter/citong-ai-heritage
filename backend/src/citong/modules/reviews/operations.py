import hmac

from sqlalchemy import text

from citong.modules.assets.commands import canonical
from citong.modules.authorization.models import CommandLookup
from citong.modules.identity.authentication import AuthError
from citong.modules.inspections.repository import identities, lock_domain, row
from citong.modules.reviews import data
from citong.modules.reviews.authority import PROFESSIONAL_ACTIONS
from citong.modules.reviews.commands import ACTIONS


class Policy:
    def __init__(self, service, kind):
        self.service, self.kind, self.ns = service, kind, service.ns
        self.action = ACTIONS[kind]
        self.key = hmac.digest(service.auth.rate_key, b"citong-expert-review-commands-v1", "sha256")
        self.commitment = hmac.digest(self.key, b"citong-review-material-v1", "sha256").hex()

    def identity_accounts(self, connection, project, target, request, account):
        data.available(self.service, connection)
        extra = []
        if hasattr(request.command, "expert_account_id"):
            extra.append(request.command.expert_account_id)
        if request.kind == "assign_inspection":
            extra.extend(
                identities(connection, self.ns, project, request.target_id, execution=True)
            )
        elif request.kind != "assign_condition":
            item = data.current(self.service, connection, project, request.target_id)
            extra.append(item["expert_account_id"])
            if item["execution_id"]:
                extra.extend(
                    identities(connection, self.ns, project, item["execution_id"], execution=True)
                )
        return tuple(sorted(set(extra), key=str))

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
        value = row(
            connection,
            f"SELECT id FROM {self.ns}.expert_review_operations WHERE project_id=:p AND account_id=:a AND actor_subject_id=:s AND key_digest=:k",
            {
                "p": scope.project_id,
                "a": scope.account_id,
                "s": scope.actor_subject_id,
                "k": self.digest(scope, request),
            },
        )
        return CommandLookup(
            scope, (scope.target,), value["id"] if value else None, "succeeded" if value else "new"
        )

    def operation(self, connection, lookup):
        value = row(
            connection,
            f"SELECT * FROM {self.ns}.expert_review_operations WHERE project_id=:p AND id=:id AND account_id=:a AND actor_subject_id=:s",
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
        old = self.operation(connection, lookup)
        item = data.current(self.service, connection, lookup.scope.project_id, old["review_id"])
        self.service.actor_allowed(decisions[0], item, self.kind)
        if self.action in PROFESSIONAL_ACTIONS:
            self.service.current_consumption_grant(connection, item)

    def ready(self, connection):
        connection.execute(
            text(
                f"INSERT INTO {self.ns}.expert_review_key_identity(id,material_commitment) VALUES(true,:v) ON CONFLICT(id) DO NOTHING"
            ),
            {"v": self.commitment},
        )
        actual = connection.execute(
            text(
                f"SELECT material_commitment FROM {self.ns}.expert_review_key_identity WHERE id FOR SHARE"
            )
        ).scalar_one()
        if not hmac.compare_digest(actual, self.commitment):
            raise AuthError("REVIEW_UNAVAILABLE", 503)
