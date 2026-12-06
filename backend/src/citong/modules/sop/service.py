import hashlib
import json
import re
from dataclasses import dataclass
from pathlib import Path
from uuid import UUID, uuid4

from sqlalchemy import text

from citong.modules.assets.commands import canonical
from citong.modules.authorization.models import CommandLookup, ResourceFacts, ResourceRef
from citong.modules.identity.authentication import AuthError
from citong.modules.inspections.repository import lock_domain, row
from citong.modules.sop.definition import TemplateDefinition, parse_for_use

READ = "sop.template.read"
ACTIONS = {
    "create": "sop.draft",
    "save": "sop.draft",
    "submit": "sop.draft",
    "approve": "sop.review",
    "return": "sop.review",
    "publish": "sop.publish",
    "disable": "sop.disable",
}
PHASE = {
    "create": "draft",
    "save": "draft",
    "submit": "in_review",
    "approve": "reviewed",
    "return": "draft",
    "publish": "published",
}
ALLOWED = {
    "save": {"draft", "reviewed", "published", "disabled"},
    "submit": {"draft"},
    "approve": {"in_review"},
    "return": {"in_review"},
    "publish": {"reviewed"},
}


def examples():
    return [
        TemplateDefinition.model_validate(v)
        for v in json.loads(
            Path(__file__).with_name("initial_templates.json").read_text(encoding="utf8")
        )
    ]


def validate_for_use(definition):
    try:
        parse_for_use(definition)
    except ValueError as exc:
        raise AuthError("REQUEST_VALIDATION_FAILED", 422) from exc


def public(event):
    return {
        **{
            k: event[k]
            for k in (
                "project_id",
                "template_id",
                "id",
                "action",
                "state",
                "account_id",
                "actor_id",
                "reason",
                "impact_scope",
                "affected_bindings",
                "request_id",
                "created_at",
                "approval_event_id",
            )
        },
        "version": str(event["version"]),
        "revision": str(event["revision"]),
        "active_revision": str(event["active_revision"]) if event["active_revision"] else None,
    }


@dataclass(frozen=True)
class Write:
    key: str
    fingerprint: str


class Adapter:
    def __init__(self, service, kind):
        self.service, self.kind = service, kind

    def resolve(self, conn, identity, *, lock):
        s = self.service
        if self.kind == "sop_collection":
            project = conn.execute(
                text(f"SELECT id FROM {s.ns}.projects WHERE id=:id"), {"id": identity}
            ).scalar_one_or_none()
            if not project:
                return None
            return ResourceFacts(
                ResourceRef(self.kind, identity),
                project,
                1,
                frozenset({READ, "sop.draft"}),
                "metadata",
                professional_required=False,
            )
        item = s.find(conn, identity, lock=lock)
        if not item:
            return None
        authors = frozenset(
            conn.execute(
                text(
                    f"SELECT DISTINCT author_actor_id FROM {s.ns}.sop_template_definitions WHERE project_id=:p AND template_id=:t AND revision<=:rev"
                ),
                {"p": item["project_id"], "t": identity, "rev": item["revision"]},
            ).scalars()
        )
        approval = s.approval(conn, item)
        return ResourceFacts(
            ResourceRef(self.kind, identity),
            item["project_id"],
            item["version"],
            frozenset({READ, *ACTIONS.values()}),
            "metadata",
            professional_scope=item["definition"]["professional_scope"],
            evidence_ready=True,
            authors_complete=bool(authors),
            authors=authors,
            review_ready=bool(approval),
            reviewers=frozenset({approval["actor_id"]}) if approval else frozenset(),
        )

    def list_ids(self, conn, project):
        return (
            conn.execute(
                text(
                    f"SELECT id FROM {self.service.ns}.sop_templates WHERE project_id=:p ORDER BY id"
                ),
                {"p": project},
            )
            .scalars()
            .all()
            if self.kind != "sop_collection"
            else [project]
        )


class Policy:
    def __init__(self, service, kind):
        self.service, self.kind, self.action = service, kind, ACTIONS[kind]

    def identity_accounts(self, conn, project, target, request, account):
        if self.kind != "publish":
            return ()
        current = self.service.find(conn, target.id)
        approval = (
            self.service.approval(conn, current)
            if current and current["project_id"] == project
            else None
        )
        return (approval["account_id"],) if approval else ()

    def lock_scope_and_lookup(self, conn, scope, request):
        lock_domain(conn, scope.project_id)
        self.service.available(conn)
        prior = conn.execute(
            text(
                f"SELECT id FROM {self.service.ns}.sop_template_events WHERE project_id=:p AND account_id=:a AND actor_id=:actor AND key_digest=:k"
            ),
            {
                "p": scope.project_id,
                "a": scope.account_id,
                "actor": scope.actor_subject_id,
                "k": request.key,
            },
        ).scalar_one_or_none()
        return CommandLookup(scope, (scope.target,), prior, "succeeded" if prior else "new")

    def check_result_visibility(self, conn, lookup, decisions):
        prior = self.service.event(conn, lookup.operation_id)
        if (
            prior["project_id"] != lookup.scope.project_id
            or prior["account_id"] != lookup.scope.account_id
        ):
            raise AuthError("RESOURCE_UNAVAILABLE", 404)


class SopService:
    def __init__(self, authorization):
        self.auth = authorization
        self.ns = authorization.ns
        for kind in ("sop_collection", "sop_template"):
            authorization.adapters[kind] = Adapter(self, kind)
        for kind in ACTIONS:
            authorization.command_policies["sop-" + kind] = Policy(self, kind)

    def available(self, conn):
        if (
            conn.execute(
                text("SELECT to_regclass(:t)"), {"t": self.ns + ".sop_templates"}
            ).scalar_one()
            is None
        ):
            raise AuthError("AUTHORIZATION_RESOURCE_UNAVAILABLE", 503)

    def find(self, conn, identity, *, version=None, lock=False):
        self.available(conn)
        return row(
            conn,
            f"SELECT e.*,d.content_digest,d.definition FROM {self.ns}.sop_templates h JOIN {self.ns}.sop_template_events e ON (e.project_id,e.template_id)=(h.project_id,h.id) JOIN {self.ns}.sop_template_definitions d ON (d.project_id,d.template_id,d.revision)=(e.project_id,e.template_id,e.revision) WHERE h.id=:t AND e.version="
            + ("h.current_version" if version is None else ":v")
            + (" FOR UPDATE OF h" if lock else ""),
            {"t": identity, "v": version},
        )

    def event(self, conn, identity):
        return row(
            conn, f"SELECT * FROM {self.ns}.sop_template_events WHERE id=:id", {"id": identity}
        )

    def approval(self, conn, item):
        if item["action"] == "approve":
            return item
        return self.event(conn, item["approval_event_id"]) if item["approval_event_id"] else None

    def check_reviewer(self, conn, current, facts, locked):
        approved = self.approval(conn, current)
        if (
            not approved
            or approved["revision"] != current["revision"]
            or approved["account_id"] not in locked
        ):
            raise AuthError("RESOURCE_VERSION_CONFLICT", 409)
        principal = self.auth._principal(conn, approved["account_id"])
        project = self.auth._project(conn, principal, current["project_id"])
        inputs = self.auth._lock_inputs(conn, principal, project)
        decision = self.auth._evaluate(
            principal,
            project,
            facts,
            "sop.review",
            inputs,
            conn.execute(text("SELECT clock_timestamp()")).scalar_one(),
        )
        if principal.actor_subject_id != approved["actor_id"] or set(
            decision.input_record_ids
        ) != set(approved["authorization_input_ids"]):
            raise AuthError("AUTH_FORBIDDEN", 403)
        return approved["id"]

    def execute(self, token, project, identity, kind, command, key, request_id):
        if not re.fullmatch(r"[A-Za-z0-9_-]{8,128}", key):
            raise AuthError("REQUEST_VALIDATION_FAILED", 422)
        content = command.model_dump(mode="json")
        target = (
            ResourceRef("sop_template", identity)
            if identity
            else ResourceRef("sop_collection", project)
        )
        fingerprint = hashlib.sha256(canonical([kind, str(target.id), content])).hexdigest()
        request = Write(
            hashlib.sha256(b"citong-sop-key-v1\0" + key.encode("ascii")).hexdigest(), fingerprint
        )
        with self.auth.command(
            token, project, "sop-" + kind, target, request, request_id=request_id
        ) as (conn, authorized):
            decision = authorized.decisions[0]
            if decision.principal.subject_kind != "person":
                raise AuthError("AUTH_FORBIDDEN", 403)
            if authorized.lookup.operation_id:
                old = self.event(conn, authorized.lookup.operation_id)
                if old["fingerprint"] != fingerprint:
                    raise AuthError("IDEMPOTENCY_CONFLICT", 409)
                authorized.recheck()
                return public(old)
            current = self.find(conn, identity, lock=True) if identity else None
            if kind in {"create", "save"}:
                validate_for_use(command.definition)
            if current and kind in {"submit", "approve", "publish"}:
                validate_for_use(current["definition"])
                if (
                    hashlib.sha256(canonical(current["definition"])).hexdigest()
                    != current["content_digest"]
                ):
                    raise AuthError("RESOURCE_VERSION_CONFLICT", 409)
            if current and current["version"] != int(command.expected_version):
                raise AuthError("RESOURCE_VERSION_CONFLICT", 409)
            if kind in ALLOWED and current["state"] not in ALLOWED[kind]:
                raise AuthError("RESOURCE_VERSION_CONFLICT", 409)
            if kind == "disable" and current["active_revision"] is None:
                raise AuthError("RESOURCE_VERSION_CONFLICT", 409)
            identity = identity or uuid4()
            version = current["version"] + 1 if current else 1
            rev = current["revision"] if current else 1
            active_revision = current["active_revision"] if current else None
            approval = None
            if kind == "publish":
                approval = self.check_reviewer(
                    conn, current, decision.resource, authorized.locked_accounts
                )
            if kind == "disable" and current["state"] == "reviewed":
                approval = self.approval(conn, current)["id"]
            previous_active = active_revision
            if kind == "save":
                rev += 1
            if kind == "publish":
                active_revision = rev
            if kind == "disable":
                active_revision = None
            phase = (
                PHASE[kind]
                if kind != "disable"
                else ("disabled" if current["state"] == "published" else current["state"])
            )
            affected = 0
            if previous_active and kind in {"publish", "disable"}:
                affected = conn.execute(
                    text(
                        f"SELECT count(*) FROM {self.ns}.sop_instance_bindings WHERE project_id=:p AND template_id=:t AND revision=:rev"
                    ),
                    {"p": project, "t": identity, "rev": previous_active},
                ).scalar_one()
            values = {
                "p": project,
                "t": identity,
                "version": version,
                "rev": rev,
                "active": active_revision,
                "phase": phase,
                "account": decision.principal.account_id,
                "actor": decision.principal.actor_subject_id,
                "member": decision.project.membership_id,
                "authv": decision.project.authorization_version,
                "inputs": list(decision.input_record_ids),
                "request": request_id,
                "event": uuid4(),
                "approval": approval,
                "action": kind,
                "reason": command.reason,
                "impact": command.impact_scope,
                "affected": affected,
                "key": request.key,
                "fingerprint": fingerprint,
            }
            if current:
                conn.execute(
                    text(
                        f"UPDATE {self.ns}.sop_templates SET current_version=:version WHERE project_id=:p AND id=:t"
                    ),
                    values,
                )
            else:
                conn.execute(
                    text(
                        f"INSERT INTO {self.ns}.sop_templates(id,project_id,current_version) VALUES(:t,:p,1)"
                    ),
                    values,
                )
            if kind in {"create", "save"}:
                definition = command.definition.model_dump(mode="json")
                conn.execute(
                    text(
                        f"INSERT INTO {self.ns}.sop_template_definitions(project_id,template_id,revision,definition,content_digest,author_account_id,author_actor_id) VALUES(:p,:t,:rev,CAST(:def AS jsonb),:digest,:account,:actor)"
                    ),
                    values
                    | {
                        "def": json.dumps(definition, ensure_ascii=False),
                        "digest": hashlib.sha256(canonical(definition)).hexdigest(),
                    },
                )
            conn.execute(
                text(
                    f"INSERT INTO {self.ns}.sop_template_events(id,project_id,template_id,version,revision,active_revision,action,state,approval_event_id,account_id,actor_id,membership_id,authorization_version,authorization_input_ids,request_id,reason,impact_scope,affected_bindings,key_digest,fingerprint) VALUES(:event,:p,:t,:version,:rev,:active,:action,:phase,:approval,:account,:actor,:member,:authv,:inputs,:request,:reason,:impact,:affected,:key,:fingerprint)"
                ),
                values,
            )
            authorized.recheck()
            if kind == "publish":
                self.check_reviewer(conn, current, decision.resource, authorized.locked_accounts)
            return public(self.event(conn, values["event"]))

    def read(self, token, project, identity, version=None):
        with self.auth.resources(
            token, project, READ, (ResourceRef("sop_template", identity),)
        ) as (conn, decisions):
            value = self.find(conn, identity, version=version)
            if not value or value["project_id"] != project:
                raise AuthError("RESOURCE_UNAVAILABLE", 404)
            allowed = []
            if version is None:
                decision = decisions[0]
                inputs = self.auth._lock_inputs(conn, decision.principal, decision.project)
                for operation, action in ACTIONS.items():
                    if (
                        operation == "create"
                        or (operation in ALLOWED and value["state"] not in ALLOWED[operation])
                        or (operation == "disable" and value["active_revision"] is None)
                    ):
                        continue
                    if self.permitted(
                        decision.principal,
                        decision.project,
                        decision.resource,
                        action,
                        inputs,
                        decision.evaluated_at,
                    ):
                        allowed.append(operation)
            return {
                **public(value),
                "definition": value["definition"],
                "content_digest": value["content_digest"],
                "allowed_actions": allowed,
            }

    def permitted(self, actor, context, facts, action, inputs, now):
        try:
            self.auth._evaluate(actor, context, facts, action, inputs, now)
        except AuthError as exc:
            if exc.status in (403, 404):
                return False
            raise
        return True

    def listing(self, token, project, limit, cursor):
        with self.auth.auth.transaction() as conn:
            identity = self.auth.auth.locked_identity(conn, token)
            actor = self.auth._principal(conn, identity.account_id)
            context = self.auth._project(conn, actor, project)
            inputs = self.auth._lock_inputs(conn, actor, context)
            key = UUID(
                bytes=hashlib.sha256(b"sop-list" + actor.account_id.bytes + project.bytes).digest()[
                    :16
                ]
            )
            after = self.auth._decode_cursor(cursor, key) if cursor else UUID(int=0)
            self.available(conn)
            lock_domain(conn, project)
            values = conn.execute(
                text(
                    f"SELECT id FROM {self.ns}.sop_templates WHERE project_id=:p AND id>:a ORDER BY id"
                ),
                {"p": project, "a": after},
            ).scalars()
            adapter = self.auth.adapters["sop_template"]
            visible = []
            for value in values:
                facts = adapter.resolve(conn, value, lock=True)
                try:
                    self.auth._evaluate(
                        actor,
                        context,
                        facts,
                        READ,
                        inputs,
                        self.auth.auth.recheck_locked_identity(conn, identity),
                    )
                except AuthError as exc:
                    if exc.status in (403, 404):
                        continue
                    raise
                item = self.find(conn, value)
                visible.append((facts, public(item) | {"name": item["definition"]["name"]}))
                if len(visible) > limit:
                    break
            now = self.auth.auth.recheck_locked_identity(conn, identity)
            inputs = self.auth._lock_inputs(conn, actor, context)
            for facts, _ in visible:
                self.auth._evaluate(actor, context, facts, READ, inputs, now)
            collection = self.auth.adapters["sop_collection"].resolve(conn, project, lock=False)
            return {
                "items": [v for _, v in visible[:limit]],
                "next_cursor": self.auth._encode_cursor(visible[limit - 1][0].ref.id, key)
                if len(visible) > limit
                else None,
                "can_create": self.permitted(actor, context, collection, READ, inputs, now)
                and self.permitted(actor, context, collection, "sop.draft", inputs, now),
            }

    def differences(self, token, project, identity, left, right):
        with self.auth.resources(
            token, project, READ, (ResourceRef("sop_template", identity),)
        ) as (conn, _):
            a, b = (self.find(conn, identity, version=v) for v in (left, right))
            if not a or not b:
                raise AuthError("RESOURCE_UNAVAILABLE", 404)
            before = {s["id"]: s for s in a["definition"]["steps"]}
            after = {s["id"]: s for s in b["definition"]["steps"]}
            return {
                "from_version": str(left),
                "to_version": str(right),
                "before_digest": a["content_digest"],
                "after_digest": b["content_digest"],
                "changed_steps": sorted(
                    k for k in before.keys() | after.keys() if before.get(k) != after.get(k)
                ),
                "changed_fields": sorted(
                    k
                    for k in a["definition"]
                    if k != "steps" and a["definition"][k] != b["definition"][k]
                ),
            }

    def bind_instance(self, conn, project, identity, instance_id):
        self.available(conn)
        lock_domain(conn, project)
        prior = row(
            conn,
            f"SELECT template_id,revision FROM {self.ns}.sop_instance_bindings WHERE project_id=:p AND instance_id=:i",
            {"p": project, "i": instance_id},
        )
        if prior:
            if prior["template_id"] != identity:
                raise AuthError("RESOURCE_VERSION_CONFLICT", 409)
            return prior["revision"]
        current = self.find(conn, identity, lock=True)
        if not current or current["project_id"] != project or not current["active_revision"]:
            raise AuthError("RESOURCE_UNAVAILABLE", 404)
        definition = current["definition"]
        if current["active_revision"] != current["revision"]:
            definition = conn.execute(
                text(
                    f"SELECT definition FROM {self.ns}.sop_template_definitions "
                    "WHERE project_id=:p AND template_id=:t AND revision=:r"
                ),
                {"p": project, "t": identity, "r": current["active_revision"]},
            ).scalar_one()
        validate_for_use(definition)
        conn.execute(
            text(
                f"INSERT INTO {self.ns}.sop_instance_bindings(project_id,instance_id,template_id,revision) VALUES(:p,:i,:t,:r)"
            ),
            {"p": project, "i": instance_id, "t": identity, "r": current["active_revision"]},
        )
        return current["active_revision"]
