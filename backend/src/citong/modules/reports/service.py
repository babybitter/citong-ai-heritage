import hashlib
import json
import re
from uuid import UUID, uuid4

from sqlalchemy import text

from citong.modules.assets.commands import canonical
from citong.modules.authorization.models import ResourceFacts, ResourceRef
from citong.modules.identity.authentication import AuthError
from citong.modules.inspections.repository import lock_domain, row
from citong.modules.reports import batches, citations, sources

READ = "report.draft.read"
PUBLISHED = "report.published.read"
RULES = {
    "generate": "report.draft",
    "edit": "report.draft",
    "submit": "report.draft",
    "approve": "report.review",
    "return": "report.review",
    "publish": "report.publish",
    "revise": "report.draft",
}
STATES = {
    "edit": ({"draft", "reviewed"}, "draft"),
    "submit": ({"draft"}, "in_review"),
    "approve": ({"in_review"}, "reviewed"),
    "return": ({"in_review"}, "draft"),
    "publish": ({"reviewed"}, "published"),
    "revise": ({"published"}, "draft"),
}


def digest(content):
    return hashlib.sha256(canonical(content)).hexdigest()


def summary(value):
    return {
        "report_id": value["report_id"],
        "code": value["code"],
        "version": str(value["version"]),
        "edition": str(value["edition"]),
        "state": value["state"],
        "title": value["snapshot"]["content"]["title"],
        "created_at": value["created_at"],
    }


def document(value):
    if digest(value["snapshot"]) != value["content_digest"]:
        raise AuthError("REPORT_SNAPSHOT_INVALID", 409)
    result = {
        k: value[k]
        for k in (
            "source_review_id",
            "source_review_version",
            "content_digest",
            "predecessor_digest",
            "changed_by_account_id",
            "changed_by_actor_id",
            "reviewer_actor_id",
            "reason",
            "snapshot",
        )
    }
    result["source_review_version"] = str(result["source_review_version"])
    return {**summary(value), **result}


class Adapter:
    def __init__(self, service, kind):
        self.service, self.kind = service, kind

    def resolve(self, conn, identity, *, lock):
        svc = self.service
        if self.kind == "report_collection":
            project = conn.execute(
                text(f"SELECT id FROM {svc.ns}.projects WHERE id=:id"), {"id": identity}
            ).scalar_one_or_none()
            if project is None:
                return None
            if lock:
                lock_domain(conn, project)
            return ResourceFacts(
                ResourceRef(self.kind, identity),
                project,
                1,
                frozenset({READ, PUBLISHED, "report.draft"}),
                "restricted",
                professional_required=False,
            )
        project = conn.execute(
            text(f"SELECT project_id FROM {svc.ns}.reports WHERE id=:id"), {"id": identity}
        ).scalar_one_or_none()
        if project is None:
            return None
        if lock:
            lock_domain(conn, project)
        value = svc.get(conn, project, identity)
        source = value["snapshot"]["source"]
        authors = frozenset(value["compiler_actors"])
        return ResourceFacts(
            ResourceRef(self.kind, identity),
            project,
            value["version"],
            frozenset({READ, PUBLISHED, *RULES.values()}),
            "restricted",
            professional_scope=source["professional_scope"],
            authors_complete=bool(authors),
            evidence_ready=bool(source["decision"] and source["observations"]),
            review_ready=value["state"] == "reviewed",
            authors=authors,
            collectors=frozenset(UUID(v) for v in source["contributors"]),
            reviewers=frozenset({value["reviewer_actor_id"]})
            if value["reviewer_actor_id"]
            else frozenset(),
        )

    def list_ids(self, conn, project):
        return [project] if self.kind == "report_collection" else []


class Reports:
    def __init__(self, reviews):
        self.reviews, self.ns, self.authorization = reviews, reviews.ns, reviews.authorization
        for kind in ("report_collection", "report"):
            self.authorization.adapters[kind] = Adapter(self, kind)

    def get(self, conn, project, identity, version=None, *, published=False):
        where = (
            "v.version=:v"
            if version is not None
            else ("v.state='published'" if published else "v.version=r.current_version")
        )
        value = row(
            conn,
            f"SELECT v.*,r.code FROM {self.ns}.reports r JOIN {self.ns}.report_versions v "
            "ON (v.project_id,v.report_id)=(r.project_id,r.id) WHERE r.project_id=:p AND r.id=:id AND "
            + where
            + " ORDER BY v.version DESC LIMIT 1",
            {"p": project, "id": identity, "v": version},
        )
        if value is None or (published and value["state"] != "published"):
            raise AuthError("RESOURCE_UNAVAILABLE", 404)
        return value

    def read(self, token, project, identity, version=None, *, published=False, export=False):
        rule = PUBLISHED if published else READ
        with self.authorization.resources(
            token, project, rule, (ResourceRef("report", identity),)
        ) as (conn, checks):
            value = self.get(conn, project, identity, version, published=published)
            sources.check_readable(
                self, conn, checks[0], value["snapshot"]["source"], export=export
            )
            self.check_context(conn, checks[0], value["snapshot"])
            return document(value)

    def listing(self, token, project, limit, cursor, published):
        rule = PUBLISHED if published else READ
        auth = self.authorization
        with auth.resources(token, project, rule, (ResourceRef("report_collection", project),)) as (
            conn,
            checks,
        ):
            decision = checks[0]
            scope = UUID(
                bytes=hashlib.sha256(
                    canonical([str(project), str(decision.principal.account_id), rule])
                ).digest()[:16]
            )
            after = auth._decode_cursor(cursor, scope) if cursor else UUID(int=0)
            candidates = (
                conn.execute(
                    text(
                        f"SELECT r.id FROM {self.ns}.reports r WHERE r.project_id=:p AND r.id>:after "
                        + (
                            f"AND EXISTS(SELECT 1 FROM {self.ns}.report_versions v WHERE (v.project_id,v.report_id)=(r.project_id,r.id) AND state='published') "
                            if published
                            else ""
                        )
                        + "ORDER BY r.id LIMIT :n"
                    ),
                    {"p": project, "after": after, "n": limit + 1},
                )
                .scalars()
                .all()
            )
            items = []
            for identity in candidates[:limit]:
                try:
                    self.authorize(
                        conn,
                        decision,
                        auth.adapters["report"].resolve(conn, identity, lock=False),
                        rule,
                    )
                    value = self.get(conn, project, identity, published=published)
                    sources.check_readable(self, conn, decision, value["snapshot"]["source"])
                    self.check_context(conn, decision, value["snapshot"])
                except AuthError as exc:
                    if exc.status not in (403, 404):
                        raise
                    continue
                items.append(summary(value))
            return {
                "items": items,
                "next_cursor": auth._encode_cursor(candidates[limit - 1], scope)
                if len(candidates) > limit
                else None,
            }

    def history(self, token, project, identity, limit, before, published):
        rule = PUBLISHED if published else READ
        with self.authorization.resources(
            token, project, rule, (ResourceRef("report", identity),)
        ) as (conn, checks):
            rows = (
                conn.execute(
                    text(
                        f"SELECT v.*,r.code FROM {self.ns}.report_versions v "
                        f"JOIN {self.ns}.reports r ON (r.project_id,r.id)=(v.project_id,v.report_id) "
                        "WHERE v.project_id=:p AND v.report_id=:id "
                        + ("AND v.version<:v " if before is not None else "")
                        + ("AND v.state='published' " if published else "")
                        + "ORDER BY v.version DESC LIMIT :take"
                    ),
                    {"p": project, "id": identity, "v": before, "take": limit + 1},
                )
                .mappings()
                .all()
            )
            available = []
            for v in rows[:limit]:
                try:
                    sources.check_readable(self, conn, checks[0], v["snapshot"]["source"])
                    self.check_context(conn, checks[0], v["snapshot"])
                except AuthError as exc:
                    if exc.status not in {403, 404, 409}:
                        raise
                    continue
                available.append(summary(v))
            return {
                "items": available,
                "next_cursor": str(rows[limit - 1]["version"]) if len(rows) > limit else None,
            }

    def authorize(self, conn, decision, facts, rule):
        auth = self.authorization
        inputs = auth._lock_inputs(conn, decision.principal, decision.project)
        now = conn.execute(text("SELECT clock_timestamp()")).scalar_one()
        return auth._evaluate(decision.principal, decision.project, facts, rule, inputs, now)

    def check_context(self, conn, decision, snapshot):
        citations.resolve(
            self, conn, decision, snapshot["content"]["citations"], must_be_effective=False
        )
        if periodic := snapshot.get("periodic"):
            batches.check_statistics(self, conn, decision, periodic["statistics"])

    def write(self, token, project, identity, command, key, request_id, *, periodic=None):
        if not isinstance(key, str) or not re.fullmatch(r"[!-~]{8,128}", key):
            raise AuthError("REQUEST_VALIDATION_FAILED", 422)
        action = command.action if identity else "generate"
        rule = RULES[action]
        scope = (
            ResourceRef("report", identity)
            if identity
            else ResourceRef("report_collection", project)
        )
        auth = self.authorization
        with auth.resources(token, project, READ, (scope,), request_id=request_id) as (
            conn,
            checks,
        ):
            decision = checks[0]
            account, actor = decision.principal.account_id, decision.principal.actor_subject_id
            args = {"p": project, "a": account, "k": hashlib.sha256(key.encode()).hexdigest()}
            parts = [str(scope.id), scope.kind, action, command.model_dump(mode="json")]
            if periodic:
                parts.append([periodic["batch_id"], periodic["metrics_digest"]])
            fingerprint = digest(parts)
            old = row(
                conn,
                f"SELECT * FROM {self.ns}.report_commands WHERE project_id=:p AND account_id=:a AND key_digest=:k",
                args,
            )
            if old:
                if old["request_digest"] != fingerprint:
                    raise AuthError("REPORT_IDEMPOTENCY_CONFLICT", 409)
                facts = auth.adapters["report"].resolve(conn, old["report_id"], lock=True)
                self.authorize(conn, decision, facts, READ)
                v = self.get(conn, project, old["report_id"], old["version"])
                sources.check_readable(self, conn, decision, v["snapshot"]["source"])
                self.check_context(conn, decision, v["snapshot"])
                return document(v)
            self.authorize(conn, decision, decision.resource, rule)
            prior = self.get(conn, project, identity) if identity else None
            if prior:
                self.check_context(conn, decision, prior["snapshot"])
                if prior["version"] != int(command.expected_version):
                    raise AuthError("RESOURCE_VERSION_CONFLICT", 409)
                if prior["state"] not in STATES[action][0]:
                    raise AuthError("REPORT_STATE_CONFLICT", 409)
            if action in {"generate", "edit", "revise"}:
                review_id = (
                    command.review_id
                    if not prior
                    else (command.review_id or prior["source_review_id"])
                )
                review_version = int(command.review_version or prior["source_review_version"])
                source = sources.collect(self, conn, decision, review_id, review_version)
                if prior and any(
                    source[k] != prior["snapshot"]["source"][k]
                    for k in ("execution_id", "component_id")
                ):
                    raise AuthError("REPORT_SOURCE_CHANGED", 409)
                content = command.content.model_dump(mode="json")
                content["citations"] = citations.resolve(
                    self, conn, decision, content["citations"], must_be_effective=True, freeze=True
                )
                snapshot = {
                    "template": {"id": "inspection-report", "version": "1"},
                    "content": content,
                    "source": source,
                }
                periodic = periodic or (prior and prior["snapshot"].get("periodic"))
                if periodic:
                    snapshot["periodic"] = periodic
                    self.check_context(conn, decision, snapshot)
            else:
                snapshot = prior["snapshot"]
                review_id, review_version = (
                    prior["source_review_id"],
                    prior["source_review_version"],
                )
                sources.check_readable(self, conn, decision, snapshot["source"])
                if action != "return":
                    citations.resolve(
                        self,
                        conn,
                        decision,
                        snapshot["content"]["citations"],
                        must_be_effective=True,
                    )
                    source = sources.collect(self, conn, decision, review_id, review_version)
                    if digest(source) != digest(snapshot["source"]):
                        raise AuthError("REPORT_SOURCE_CHANGED", 409)
                    if (
                        not snapshot["content"]["body"].strip()
                        or not source["decision"]
                        or source["state"] not in {"confirmed", "corrected", "false_positive"}
                    ):
                        raise AuthError("REPORT_CONTENT_INCOMPLETE", 409)
            new_version = prior["version"] + 1 if prior else 1
            edition = prior["edition"] + int(action == "revise") if prior else 1
            report_id = identity or uuid4()
            state = STATES[action][1] if prior else "draft"
            predecessor = (
                prior["content_digest"]
                if action == "revise"
                else (prior["predecessor_digest"] if prior else None)
            )
            if action in {"generate", "edit", "revise"}:
                snapshot.update(
                    report_id=str(report_id), edition=str(edition), predecessor_digest=predecessor
                )
            compilers = set(prior["compiler_actors"]) if prior else set()
            if action in {"generate", "edit", "revise"}:
                compilers.add(actor)
            reviewer = (
                actor
                if action == "approve"
                else (prior["reviewer_actor_id"] if action == "publish" else None)
            )
            if prior:
                conn.execute(
                    text(
                        f"UPDATE {self.ns}.reports SET current_version=:v WHERE project_id=:p AND id=:id"
                    ),
                    {"p": project, "id": report_id, "v": new_version},
                )
            else:
                conn.execute(
                    text(
                        f"INSERT INTO {self.ns}.reports(id,project_id,code,current_version) VALUES(:id,:p,:code,1)"
                    ),
                    {"p": project, "id": report_id, "code": "CT-" + report_id.hex.upper()},
                )
            params = args | {
                "id": report_id,
                "v": new_version,
                "edition": edition,
                "state": state,
                "r": review_id,
                "rv": review_version,
                "snapshot": json.dumps(snapshot, ensure_ascii=False),
                "digest": digest(snapshot),
                "previous": predecessor,
                "authors": sorted(compilers, key=str),
                "reviewer": reviewer,
                "actor": actor,
                "reason": command.reason,
                "request": fingerprint,
            }
            conn.execute(
                text(
                    f"INSERT INTO {self.ns}.report_versions(project_id,report_id,version,edition,state,source_review_id,source_review_version,"
                    "snapshot,content_digest,predecessor_digest,compiler_actors,reviewer_actor_id,changed_by_account_id,changed_by_actor_id,reason) "
                    "VALUES(:p,:id,:v,:edition,:state,:r,:rv,CAST(:snapshot AS jsonb),:digest,:previous,:authors,:reviewer,:a,:actor,:reason)"
                ),
                params,
            )
            conn.execute(
                text(
                    f"INSERT INTO {self.ns}.report_commands(project_id,account_id,key_digest,request_digest,report_id,version)"
                    " VALUES(:p,:a,:k,:request,:id,:v)"
                ),
                params,
            )
            self.authorize(conn, decision, decision.resource, rule)
            citations.resolve(
                self,
                conn,
                decision,
                snapshot["content"]["citations"],
                must_be_effective=action != "return",
            )
            auth._event(
                conn, request_id, account, project, rule, "allow", "ALLOWED", decisions=(decision,)
            )
            return document(self.get(conn, project, report_id, new_version))
