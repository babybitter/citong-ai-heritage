import hmac
from dataclasses import dataclass, field
from uuid import UUID

from sqlalchemy import text

from citong.modules.authorization.models import CommandLookup, ResourceFacts, ResourceRef
from citong.modules.identity.authentication import AuthError
from citong.modules.inspections.repository import lock_domain, row

ACTIONS = {
    "create": "followup.manage",
    "reassign": "followup.manage",
    "route": "followup.manage",
    "return": "followup.manage",
    "cancel": "followup.manage",
    "reopen": "followup.manage",
    "start": "followup.feedback",
    "feedback": "followup.feedback",
    "accept": "followup.close.professional",
    "close": "followup.close.checked",
}


@dataclass(frozen=True)
class Request:
    kind: str
    body: object
    target: UUID
    fingerprint: str
    key: str = field(repr=False)


def available(service, conn):
    if (
        conn.scalar(text("SELECT to_regclass(:name)"), {"name": service.ns + ".followup_tasks"})
        is None
    ):
        raise AuthError("FOLLOWUP_UNAVAILABLE", 503)


def current(service, conn, project, identity, version=None):
    value = row(
        conn,
        f"""SELECT t.*, v.*, t.created_at AS opened_at FROM {service.ns}.followup_tasks t
        JOIN {service.ns}.followup_task_versions v ON v.project_id=t.project_id AND v.followup_id=t.id
        AND v.version=COALESCE(:version,t.current_version) WHERE t.project_id=:p AND t.id=:id""",
        {"p": project, "id": identity, "version": version},
    )
    if not value:
        raise AuthError("RESOURCE_UNAVAILABLE", 404)
    return dict(value)


class Adapter:
    def __init__(self, service, kind):
        self.service, self.kind = service, kind

    def resolve(self, conn, resource_id, *, lock):
        service = self.service
        available(service, conn)
        table = "conditions" if self.kind == "followup_condition" else "followup_tasks"
        head = row(
            conn,
            f"SELECT project_id,current_version FROM {service.ns}.{table} WHERE id=:id",
            {"id": resource_id},
        )
        if not head:
            return None
        p = head["project_id"]
        if lock:
            lock_domain(conn, p)
        ref = ResourceRef(self.kind, resource_id)
        if self.kind == "followup_condition":
            return ResourceFacts(
                ref, p, head["current_version"], frozenset({"followup.manage"}), "metadata"
            )
        task = current(service, conn, p, resource_id)
        return ResourceFacts(
            ref,
            p,
            task["version"],
            frozenset({"task.read", *ACTIONS.values()}),
            "metadata",
            professional_scope=task["professional_scope"],
            authors_complete=True,
            executors=frozenset({task["assignee_actor_id"]}),
            evidence_ready=task["feedback"] is not None and not task["missing_views"],
            professional_required=True,
        )

    def list_ids(self, conn, project):
        return conn.scalars(
            text(
                f"SELECT id FROM {self.service.ns}.followup_tasks WHERE project_id=:p ORDER BY id"
            ),
            {"p": project},
        ).all()


class Policy:
    def __init__(self, service, kind):
        self.service, self.kind, self.action = service, kind, ACTIONS[kind]
        self.secret = hmac.digest(
            service.auth.rate_key, b"citong-followup-idempotency-v1", "sha256"
        )

    def digest(self, request):
        return hmac.digest(self.secret, request.key.encode("ascii"), "sha256").hex()

    def identity_accounts(self, conn, project, target, request, account):
        available(self.service, conn)
        extras = {
            getattr(request.body, k, None) for k in ("assignee_account_id", "expert_account_id")
        }
        if self.kind != "create":
            task = current(self.service, conn, project, target.id)
            extras.update(
                (task["assignee_account_id"], task["expert_account_id"], task["manager_account_id"])
            )
        return tuple(sorted(extras - {None}, key=str))

    def lock_scope_and_lookup(self, conn, scope, request):
        lock_domain(conn, scope.project_id)
        table = self.service.ns + ".followup_key_identity"
        commit = hmac.digest(self.secret, b"key commitment", "sha256").hex()
        conn.execute(
            text(f"INSERT INTO {table} VALUES(true,:k) ON CONFLICT DO NOTHING"), {"k": commit}
        )
        if conn.scalar(text(f"SELECT commitment FROM {table} WHERE id FOR SHARE")) != commit:
            raise AuthError("FOLLOWUP_UNAVAILABLE", 503)
        old = row(
            conn,
            f"SELECT id FROM {self.service.ns}.followup_operations WHERE project_id=:p AND account_id=:a AND actor_subject_id=:s AND key_digest=:k",
            {
                "p": scope.project_id,
                "a": scope.account_id,
                "s": scope.actor_subject_id,
                "k": self.digest(request),
            },
        )
        return CommandLookup(
            scope, (scope.target,), old["id"] if old else None, "succeeded" if old else "new"
        )

    def check_result_visibility(self, conn, lookup, decisions):
        if self.kind != "create":
            task = current(self.service, conn, lookup.scope.project_id, lookup.scope.target.id)
            self.service.check_actor(self.kind, decisions[0].principal, task)


def assign(service, conn, manager, task_id, account, action, valid_until):
    p = manager.project.id
    target = service.authorization._principal(conn, account)
    membership = service.authorization._project(conn, target, p)
    at = conn.scalar(text("SELECT clock_timestamp()"))
    if valid_until <= at:
        raise AuthError("AUTH_FORBIDDEN", 403)
    for kind, actions in (("assignment", [action]), ("access_scope", ["task.read"])):
        service.reviews.insert(
            conn,
            "resource_authorizations",
            {
                "project_id": p,
                "kind": kind,
                "membership_id": membership.membership_id,
                "account_id": account,
                "resource_type": "followup",
                "resource_id": task_id,
                "verification_status": "verified",
                "allowed_actions": actions,
                "data_classes": ["metadata"],
                "allowed_purposes": [],
                "proof_reference": "followup-dispatch/" + action,
                "verified_by_account_id": manager.principal.account_id,
                "valid_from": at,
                "valid_until": valid_until,
            },
        )


def dispatch_deadline(service, conn, p, actor_decision):
    until = conn.scalar(
        text(f"""SELECT min(valid_until) FROM {service.ns}.resource_authorizations
        WHERE project_id=:p AND id=ANY(:ids) AND verification_status='verified' AND revoked_at IS NULL"""),
        {"p": p, "ids": list(actor_decision.input_record_ids)},
    )
    if not until:
        raise AuthError("AUTH_FORBIDDEN", 403)
    return until


def revoke_dispatch(service, conn, p, task_id, action):
    conn.execute(
        text(f"""UPDATE {service.ns}.resource_authorizations SET revoked_at=clock_timestamp()
        WHERE project_id=:p AND resource_type='followup' AND resource_id=:id
        AND proof_reference=:ref AND revoked_at IS NULL"""),
        {"p": p, "id": task_id, "ref": "followup-dispatch/" + action},
    )
