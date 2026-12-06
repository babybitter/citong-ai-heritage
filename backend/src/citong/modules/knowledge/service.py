import hashlib
import re
from contextlib import nullcontext
from uuid import UUID, uuid4

from sqlalchemy import text

from citong.modules.assets.commands import canonical
from citong.modules.authorization.models import ResourceFacts, ResourceRef
from citong.modules.conditions.data import public
from citong.modules.identity.authentication import AuthError
from citong.modules.inspections.repository import lock_domain, row
from citong.modules.knowledge.assistance import record_run
from citong.modules.knowledge.contracts import KnowledgeSummary
from citong.modules.knowledge.lexical import INDEX_VERSION, rank, split_original

RULE = {
    "revise": "knowledge.draft",
    "submit": "knowledge.draft",
    "review": "knowledge.review",
    "publish": "knowledge.publish",
    "withdraw": "knowledge.publish",
}
ALLOWED = {
    "quarantined": (),
    "draft": ("revise", "submit"),
    "in_review": ("revise", "review"),
    "reviewed": ("revise", "publish"),
    "effective": ("revise", "withdraw"),
    "withdrawn": ("revise",),
    "superseded": (),
}


def clock(conn):
    return conn.scalar(text("SELECT clock_timestamp()"))


class KnowledgeService:
    def __init__(self, auth):
        self.auth = auth.auth
        self.authorization = auth
        self.ns = auth.ns

    def available(self, conn):
        if (
            conn.scalar(
                text("SELECT to_regclass(:name)"), {"name": self.ns + ".knowledge_documents"}
            )
            is None
        ):
            raise AuthError("KNOWLEDGE_UNAVAILABLE", 503)

    def load(self, conn, p, identity, version=None):
        x = row(
            conn,
            f"""SELECT d.id AS document_id,d.code,d.quarantined_source,d.revision,e.*,ev.state,ev.basis,
            (SELECT max(x.version) FROM {self.ns}.knowledge_editions x WHERE x.project_id=d.project_id AND x.document_id=d.id) AS latest_version,
            (SELECT array_agg(DISTINCT x.author_actor_id) FROM {self.ns}.knowledge_editions x WHERE x.project_id=d.project_id AND x.document_id=d.id AND x.version<=e.version) AS authors,
            (SELECT x.account_id FROM {self.ns}.knowledge_events x WHERE x.project_id=d.project_id AND x.document_id=d.id AND x.version=e.version AND x.state='reviewed' ORDER BY x.revision DESC LIMIT 1) AS reviewer_account,
            (SELECT x.actor_id FROM {self.ns}.knowledge_events x WHERE x.project_id=d.project_id AND x.document_id=d.id AND x.version=e.version AND x.state='reviewed' ORDER BY x.revision DESC LIMIT 1) AS reviewer_actor,
            (SELECT max(x.version) FROM {self.ns}.knowledge_events x WHERE x.project_id=d.project_id AND x.document_id=d.id AND x.state='effective') AS latest_published,
            EXISTS(SELECT 1 FROM {self.ns}.knowledge_events x WHERE x.project_id=d.project_id AND x.document_id=d.id AND x.version=e.version AND x.state='effective') AS ever_published
            FROM {self.ns}.knowledge_documents d JOIN LATERAL(SELECT v.* FROM {self.ns}.knowledge_editions v WHERE v.project_id=d.project_id AND v.document_id=d.id
               AND (CAST(:v AS bigint) IS NULL OR v.version=:v) ORDER BY v.version DESC LIMIT 1) e ON true
            JOIN LATERAL(SELECT * FROM {self.ns}.knowledge_events s WHERE s.project_id=d.project_id AND s.document_id=d.id AND s.version=e.version ORDER BY s.revision DESC LIMIT 1) ev ON true
            WHERE d.project_id=:p AND d.id=:id""",
            {"p": p, "id": identity, "v": version},
        )
        if not x:
            raise AuthError("RESOURCE_UNAVAILABLE", 404)
        value = dict(x)
        if value["state"] == "effective" and value["version"] != value["latest_published"]:
            value["state"] = "superseded"
        return value

    def facts(self, p, item):
        if item is None:
            return ResourceFacts(
                ResourceRef("knowledge_collection", p),
                p,
                1,
                frozenset({"knowledge.draft", "knowledge.test"}),
                "metadata",
            )
        reviewed = item["reviewer_actor"]
        return ResourceFacts(
            ResourceRef("knowledge_document", item["document_id"]),
            p,
            item["revision"],
            frozenset(
                {
                    "knowledge.draft",
                    "knowledge.review",
                    "knowledge.publish",
                    "knowledge.search",
                    "knowledge.test",
                }
            ),
            "metadata",
            professional_scope=item["professional_scope"],
            authors_complete=True,
            evidence_ready=bool(item["source_sha256"] and item["rights_reference"]),
            review_ready=bool(reviewed),
            authors=frozenset(item["authors"]),
            reviewers=frozenset([reviewed]) if reviewed else frozenset(),
        )

    def identity(self, conn, token, p, extras=()):
        identity = self.auth.locked_identity(conn, token, extra_accounts=tuple(extras))
        principal = self.authorization._principal(conn, identity.account_id)
        project = self.authorization._project(conn, principal, p)
        inputs = self.authorization._lock_inputs(conn, principal, project)
        return identity, principal, project, inputs

    def evaluate(self, ctx, item, action, at):
        _, principal, project, inputs = ctx
        return self.authorization._evaluate(
            principal, project, self.facts(project.id, item), action, inputs, at
        )

    def can(self, ctx, item, action, at):
        try:
            self.evaluate(ctx, item, action, at)
            return True
        except AuthError as exc:
            if exc.status == 403:
                return False
            raise

    def actions(self, ctx, item, at):
        return [
            a
            for a in ALLOWED[item["state"]]
            if (a == "withdraw" or item["version"] == item["latest_version"])
            and self.can(ctx, item, RULE[a], at)
        ]

    def admin(self, ctx, item, at):
        return any(
            self.can(ctx, item, action, at)
            for action in ("knowledge.draft", "knowledge.review", "knowledge.publish")
        )

    def summary(self, ctx, item, at, admin=False):
        value = {k: item[k] for k in KnowledgeSummary.model_fields if k in item}
        value["revision"] = str(item["revision"])
        value["allowed_actions"] = self.actions(ctx, item, at) if admin else []
        return public(value)

    def fragments(self, conn, item, ordinal=None):
        return [
            dict(v)
            for v in conn.execute(
                text(f"""SELECT document_id,version,ordinal,start_offset,end_offset,page_from,page_to,paragraph,text
              FROM {self.ns}.knowledge_fragments WHERE project_id=:p AND document_id=:id AND version=:v
              AND (CAST(:ordinal AS integer) IS NULL OR ordinal=:ordinal) ORDER BY ordinal"""),
                {
                    "p": item["project_id"],
                    "id": item["document_id"],
                    "v": item["version"],
                    "ordinal": ordinal,
                },
            ).mappings()
        ]

    def read(self, token, p, identity, version, ordinal, request_id):
        with self.auth.transaction() as conn:
            ctx = self.identity(conn, token, p)
            self.available(conn)
            lock_domain(conn, p)
            item = self.load(conn, p, identity, version)
            at = self.auth.recheck_locked_identity(conn, ctx[0])
            administer = self.admin(ctx, item, at)
            if ordinal is None and not administer:
                raise AuthError("AUTH_FORBIDDEN", 403)
            if ordinal is not None:
                self.evaluate(ctx, item, "knowledge.search", at)
                if not item["ever_published"] and not administer:
                    raise AuthError("RESOURCE_UNAVAILABLE", 404)
            value = self.summary(ctx, item, at, administer)
            fragments = self.fragments(conn, item, ordinal)
            if ordinal is not None and not fragments:
                raise AuthError("RESOURCE_UNAVAILABLE", 404)
            self.authorization._event(
                conn,
                request_id,
                ctx[1].account_id,
                p,
                "knowledge.search" if ordinal else "knowledge.draft",
                "allow",
                "ALLOWED",
            )
            if ordinal is not None:
                return {"document": value, "fragment": public(fragments[0])}
            versions = conn.scalars(
                text(
                    f"SELECT version FROM {self.ns}.knowledge_editions WHERE project_id=:p AND document_id=:id ORDER BY version DESC"
                ),
                {"p": p, "id": identity},
            )
            return {
                **value,
                "original_text": item["original_text"],
                "fragments": public(fragments),
                "versions": [str(v) for v in versions],
            }

    def select(
        self,
        token,
        p,
        request_id,
        *,
        search=None,
        material=None,
        limit=50,
        cursor=None,
        assistance=None,
        key=None,
        connection=None,
        initiator_account_id=None,
    ):
        if not 1 <= limit <= 100 or (search is not None and not 1 <= len(search.strip()) <= 200):
            raise AuthError("REQUEST_VALIDATION_FAILED", 422)
        with self.auth.transaction() if connection is None else nullcontext(connection) as conn:
            if initiator_account_id is None:
                ctx = self.identity(conn, token, p)
            else:
                if connection is None or token is not None or assistance is None:
                    raise ValueError("worker_search_requires_bound_transaction")
                actor = self.authorization._principal(conn, initiator_account_id)
                project = self.authorization._project(conn, actor, p)
                ctx = None, actor, project, self.authorization._lock_inputs(conn, actor, project)
            self.available(conn)
            lock_domain(conn, p)
            at = self.auth.recheck_locked_identity(conn, ctx[0]) if ctx[0] else clock(conn)
            owner = UUID(
                bytes=hashlib.sha256(
                    ctx[1].account_id.bytes + p.bytes + b"knowledge-admin-v1"
                ).digest()[:16]
            )
            after = self.authorization._decode_cursor(cursor, owner) if cursor else UUID(int=0)
            rows = conn.execute(
                text(f"""SELECT d.id,(SELECT max(ev.version) FROM {self.ns}.knowledge_events ev
                  WHERE ev.project_id=d.project_id AND ev.document_id=d.id AND ev.state='effective') AS published
                  FROM {self.ns}.knowledge_documents d WHERE d.project_id=:p AND d.id>:after ORDER BY d.id"""),
                {"p": p, "after": after},
            )
            entries = []
            fragments = []
            documents = {}
            for identity, published in rows:
                if search is not None and published is None:
                    continue
                item = self.load(conn, p, identity, published if search is not None else None)
                if search is None:
                    if self.admin(ctx, item, at):
                        entries.append(item)
                        if len(entries) > limit:
                            break
                elif (
                    item["state"] == "effective"
                    and not item["quarantined_source"]
                    and item["valid_from"] <= at
                    and (item["valid_until"] is None or at < item["valid_until"])
                    and (not material or material in item["materials"])
                    and self.can(ctx, item, "knowledge.search", at)
                ):
                    documents[identity] = item
                    fragments.extend(self.fragments(conn, item))
            at = self.auth.recheck_locked_identity(conn, ctx[0]) if ctx[0] else clock(conn)
            self.authorization._event(
                conn,
                request_id,
                ctx[1].account_id,
                p,
                "knowledge.search" if search is not None else "knowledge.draft",
                "allow",
                "ALLOWED",
            )
            if search is None:
                return {
                    "items": [
                        self.summary(ctx, i, at, True)
                        for i in entries[:limit]
                        if self.admin(ctx, i, at)
                    ],
                    "can_import": self.can(ctx, None, "knowledge.draft", at),
                    "next_cursor": self.authorization._encode_cursor(
                        entries[limit - 1]["document_id"], owner
                    )
                    if len(entries) > limit
                    else None,
                }
            valid = {
                i
                for i, r in documents.items()
                if self.can(ctx, r, "knowledge.search", at)
                and (r["valid_until"] is None or at < r["valid_until"])
            }
            hits = rank(search, [f for f in fragments if f["document_id"] in valid], limit)
            response = {
                "index_version": INDEX_VERSION,
                "evaluated_at": at,
                "items": [
                    {
                        "document": self.summary(ctx, documents[h["document_id"]], at),
                        "score": h["score"],
                        "fragment": public({k: v for k, v in h.items() if k != "score"}),
                    }
                    for h in hits
                ],
            }
            if assistance is not None:
                if not hits:
                    self.authorization._evaluate(
                        ctx[1],
                        ctx[2],
                        ResourceFacts(
                            ResourceRef("knowledge_collection", p),
                            p,
                            1,
                            frozenset({"knowledge.search"}),
                            "metadata",
                        ),
                        "knowledge.search",
                        ctx[3],
                        at,
                    )
                return record_run(conn, self.ns, p, ctx[1].account_id, assistance, key, response)
            return response

    def command(self, token, p, kind, body, key, request_id, document=None):
        if not isinstance(key, str) or not re.fullmatch(r"[!-~]{8,128}", key):
            raise AuthError("REQUEST_VALIDATION_FAILED", 422)
        auth = self.authorization
        fingerprint = hashlib.sha256(
            canonical(
                {"action": kind, "document": str(document), "body": body.model_dump(mode="json")}
            )
        ).hexdigest()
        digest = hashlib.sha256(b"knowledge-idempotency-v1\0" + key.encode("ascii")).hexdigest()
        with self.auth.transaction() as conn:
            self.available(conn)
            if kind == "import":
                document = conn.scalar(
                    text(
                        f"SELECT id FROM {self.ns}.knowledge_documents WHERE project_id=:p AND code=:c"
                    ),
                    {"p": p, "c": body.code},
                )
            preview = (
                self.load(conn, p, document, int(body.version) if kind != "import" else None)
                if document
                else None
            )
            reviewer = preview["reviewer_account"] if preview and kind == "publish" else None
            ctx = self.identity(conn, token, p, (reviewer,) if reviewer else ())
            actor = ctx[1]
            lock_domain(conn, p)
            if kind == "import":
                document = conn.scalar(
                    text(
                        f"SELECT id FROM {self.ns}.knowledge_documents WHERE project_id=:p AND code=:c"
                    ),
                    {"p": p, "c": body.code},
                )
            item = (
                self.load(conn, p, document, int(body.version) if kind != "import" else None)
                if document
                else None
            )
            action = RULE["revise" if kind == "import" else kind]
            at = self.auth.recheck_locked_identity(conn, ctx[0])
            allowed = self.evaluate(ctx, item, action, at)
            existing = row(
                conn,
                f"SELECT * FROM {self.ns}.knowledge_events WHERE project_id=:p AND account_id=:a AND key_digest=:k",
                {"p": p, "a": actor.account_id, "k": digest},
            )
            if existing:
                if existing["fingerprint"] != fingerprint:
                    raise AuthError("KNOWLEDGE_COMMAND_CONFLICT", 409)
                return self.receipt(existing)
            if kind == "import":
                document, version, state, new_revision, prior = self.import_edition(
                    conn, p, actor, body, item
                )
                if prior:
                    return self.receipt(prior)
                basis = body.reason
            else:
                if item["revision"] != int(body.expected_revision):
                    raise AuthError("RESOURCE_VERSION_CONFLICT", 409)
                if kind not in self.actions(ctx, item, at):
                    raise AuthError("KNOWLEDGE_STATE_CONFLICT", 409)
                if kind == "publish":
                    if reviewer != item["reviewer_account"] or not reviewer:
                        raise AuthError("KNOWLEDGE_STATE_CONFLICT", 409)
                    expert = auth._principal(conn, reviewer)
                    project = auth._project(conn, expert, p)
                    reviewer_ctx = (None, expert, project, auth._lock_inputs(conn, expert, project))
                    self.evaluate(reviewer_ctx, item, "knowledge.review", clock(conn))
                    if item["valid_until"] and item["valid_until"] <= clock(conn):
                        raise AuthError("KNOWLEDGE_STATE_CONFLICT", 409)
                state = {
                    "submit": "in_review",
                    "review": "reviewed",
                    "publish": "effective",
                    "withdraw": "withdrawn",
                }[kind]
                version, new_revision, basis = item["version"], item["revision"] + 1, body.basis
            event = {
                "p": p,
                "d": document,
                "rev": new_revision,
                "v": version,
                "s": state,
                "basis": basis,
                "a": actor.account_id,
                "actor": actor.actor_subject_id,
                "op": uuid4(),
                "rq": request_id,
                "key": digest,
                "f": fingerprint,
            }
            if new_revision > 1:
                conn.execute(
                    text(
                        f"UPDATE {self.ns}.knowledge_documents SET revision=:rev WHERE project_id=:p AND id=:d"
                    ),
                    event,
                )
            saved = row(
                conn,
                f"""INSERT INTO {self.ns}.knowledge_events(project_id,document_id,revision,version,state,basis,actor_id,account_id,operation_id,request_id,key_digest,fingerprint)
                       VALUES(:p,:d,:rev,:v,:s,:basis,:actor,:a,:op,:rq,:key,:f) RETURNING *""",
                event,
            )
            at = self.auth.recheck_locked_identity(conn, ctx[0])
            self.evaluate(ctx, item, action, at)
            auth._event(
                conn,
                request_id,
                actor.account_id,
                p,
                action,
                "allow",
                "ALLOWED",
                decisions=(allowed,),
            )
            return self.receipt(saved)

    def import_edition(self, conn, p, actor, body, item):
        raw = body.model_dump(mode="json", exclude={"reason", "expected_revision"})
        fingerprint = hashlib.sha256(canonical(raw)).hexdigest()
        if item:
            prior = row(
                conn,
                f"""SELECT e.fingerprint AS edition_hash,v.* FROM {self.ns}.knowledge_editions e JOIN {self.ns}.knowledge_events v
                 ON (v.project_id,v.document_id,v.version)=(e.project_id,e.document_id,e.version)
                 WHERE e.project_id=:p AND e.document_id=:d AND e.edition=:e ORDER BY v.revision LIMIT 1""",
                {"p": p, "d": item["document_id"], "e": body.edition},
            )
            if prior:
                if prior["edition_hash"] != fingerprint:
                    raise AuthError("KNOWLEDGE_COMMAND_CONFLICT", 409)
                return None, None, None, None, prior
            if body.expected_revision is None or int(body.expected_revision) != item["revision"]:
                raise AuthError("RESOURCE_VERSION_CONFLICT", 409)
            if item["quarantined_source"]:
                raise AuthError("KNOWLEDGE_STATE_CONFLICT", 409)
            identity, v, revision = (
                item["document_id"],
                item["latest_version"] + 1,
                item["revision"] + 1,
            )
        else:
            if body.expected_revision is not None:
                raise AuthError("RESOURCE_VERSION_CONFLICT", 409)
            identity, v, revision = uuid4(), 1, 1
            conn.execute(
                text(
                    f"INSERT INTO {self.ns}.knowledge_documents(id,project_id,code,quarantined_source,revision) VALUES(:d,:p,:c,:q,1)"
                ),
                {"d": identity, "p": p, "c": body.code, "q": body.origin == "legacy_quarantine"},
            )
        parts = split_original(body.original_text)
        if not parts or len(parts) > 2000:
            raise AuthError("REQUEST_VALIDATION_FAILED", 422)
        record = {
            **body.model_dump(),
            "p": p,
            "d": identity,
            "v": v,
            "sha": hashlib.sha256(body.original_text.encode()).hexdigest(),
            "fingerprint": fingerprint,
            "a": actor.account_id,
            "actor": actor.actor_subject_id,
        }
        conn.execute(
            text(f"""INSERT INTO {self.ns}.knowledge_editions(project_id,document_id,version,edition,title,source_reference,rights_reference,professional_scope,
            materials,applicability,original_text,source_sha256,fingerprint,valid_from,valid_until,author_account_id,author_actor_id)
            VALUES(:p,:d,:v,:edition,:title,:source_reference,:rights_reference,:professional_scope,:materials,:applicability,:original_text,:sha,:fingerprint,:valid_from,:valid_until,:a,:actor)"""),
            record,
        )
        conn.execute(
            text(f"""INSERT INTO {self.ns}.knowledge_fragments(project_id,document_id,version,ordinal,start_offset,end_offset,page_from,page_to,paragraph,text)
            VALUES(:p,:d,:v,:ordinal,:start_offset,:end_offset,:page_from,:page_to,:paragraph,:text)"""),
            [{**part, "p": p, "d": identity, "v": v} for part in parts],
        )
        return (
            identity,
            v,
            "quarantined" if body.origin == "legacy_quarantine" else "draft",
            revision,
            None,
        )

    @staticmethod
    def receipt(event):
        return {
            "operation_id": str(event["operation_id"]),
            "state": "succeeded",
            "result": {
                "document_id": str(event["document_id"]),
                "revision": str(event["revision"]),
                "version": str(event["version"]),
                "state": event["state"],
            },
        }
