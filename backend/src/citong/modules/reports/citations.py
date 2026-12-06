from uuid import UUID

from sqlalchemy import text

from citong.modules.identity.authentication import AuthError
from citong.modules.knowledge.service import KnowledgeService


def resolve(service, conn, decision, citations, *, must_be_effective, freeze=False):
    if not any("document_id" in citation for citation in citations):
        return citations
    auth = service.authorization
    project = decision.project.id
    knowledge = KnowledgeService(auth)
    knowledge.available(conn)
    inputs = auth._lock_inputs(conn, decision.principal, decision.project)
    checked = {}
    result = []
    for citation in citations:
        if "document_id" not in citation:
            result.append(citation)
            continue
        document = UUID(str(citation["document_id"]))
        version = int(citation["version"])
        if (document, version) not in checked:
            item = knowledge.load(conn, project, document, version)
            at = conn.scalar(text("SELECT clock_timestamp()"))
            facts = knowledge.facts(project, item)
            auth._evaluate(
                decision.principal, decision.project, facts, "knowledge.search", inputs, at
            )
            if not any(
                grant["kind"] == "data_use"
                and auth._valid(grant, at)
                and "knowledge.search" in grant["allowed_actions"]
                and facts.classification in grant["data_classes"]
                and "report" in grant["allowed_purposes"]
                and (grant["resource_type"], grant["resource_id"])
                in {("project", project), ("knowledge_document", document)}
                for grant in inputs[2]
            ):
                raise AuthError("AUTH_FORBIDDEN", 403)
            if must_be_effective and (
                item["quarantined_source"]
                or item["state"] != "effective"
                or at < item["valid_from"]
                or (item["valid_until"] is not None and at >= item["valid_until"])
            ):
                raise AuthError("KNOWLEDGE_STATE_CONFLICT", 409)
            checked[document, version] = item
        if not freeze:
            result.append(citation)
            continue
        item = checked[document, version]
        fragments = knowledge.fragments(conn, item, citation["ordinal"])
        if not fragments:
            raise AuthError("RESOURCE_UNAVAILABLE", 404)
        fragment = fragments[0]
        result.append(
            {
                "document_id": str(document),
                "version": str(version),
                "ordinal": fragment["ordinal"],
                **{
                    key: item[key]
                    for key in (
                        "title",
                        "edition",
                        "source_sha256",
                        "source_reference",
                        "rights_reference",
                    )
                },
                **{
                    key: fragment[key]
                    for key in ("start_offset", "end_offset", "page_from", "page_to", "paragraph")
                },
                "location": f"第 {fragment['page_from']}–{fragment['page_to']} 页，第 {fragment['paragraph']} 段，片段 {fragment['ordinal']}",
                "excerpt": fragment["text"],
                "limitations": item["applicability"],
            }
        )
    return result
