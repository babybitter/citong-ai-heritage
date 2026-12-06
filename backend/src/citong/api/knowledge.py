from uuid import UUID

from fastapi import APIRouter, Request

from citong.api.assets import key, query
from citong.api.authentication import register_request_body, request_body, request_id, token
from citong.api.contracts import VersionString, error_responses
from citong.modules.identity.authentication import AuthError
from citong.modules.knowledge import contracts as m

router = APIRouter(tags=["knowledge"])
BASE = "/projects/{project_id}/knowledge"
DOCS = BASE + "/documents"
VERSION = DOCS + "/{document_id}/versions/{version}"
ERRORS = error_responses(401, 403, 404, 409, 413, 415, 422, 500, 503)


def service(req):
    v = getattr(req.app.state, "knowledge", None)
    if not v:
        raise AuthError("KNOWLEDGE_UNAVAILABLE", 503)
    return v


@router.get(BASE + "/search", response_model=m.KnowledgeSearch, responses=ERRORS)
def search_knowledge(
    request: Request, project_id: UUID, q: str, material: str | None = None, limit: int = 10
):
    query(request, {"q", "material", "limit"})
    if material is not None and not 1 <= len(material) <= 200:
        raise AuthError("REQUEST_VALIDATION_FAILED", 422)
    return service(request).select(
        token(request), project_id, request_id(request), search=q, material=material, limit=limit
    )


@router.get(DOCS, response_model=m.KnowledgeAdminPage, responses=ERRORS)
def list_knowledge(request: Request, project_id: UUID, limit: int = 50, cursor: str | None = None):
    query(request, {"limit", "cursor"})
    return service(request).select(
        token(request), project_id, request_id(request), limit=limit, cursor=cursor
    )


@router.get(VERSION, response_model=m.KnowledgeEdition, responses=ERRORS)
def read_knowledge_edition(
    request: Request, project_id: UUID, document_id: UUID, version: VersionString
):
    query(request, set())
    return service(request).read(
        token(request), project_id, document_id, int(version), None, request_id(request)
    )


@router.get(VERSION + "/fragments/{ordinal}", response_model=m.KnowledgeCitation, responses=ERRORS)
def read_knowledge_citation(
    request: Request, project_id: UUID, document_id: UUID, version: VersionString, ordinal: int
):
    query(request, set())
    return service(request).read(
        token(request), project_id, document_id, int(version), ordinal, request_id(request)
    )


@router.post(
    DOCS + "/import",
    response_model=m.KnowledgeCommandResponse,
    responses=ERRORS,
    openapi_extra={"x-body-budget-bytes": 1048576},
)
@request_body(max_bytes=1048576)
def import_knowledge(request: Request, project_id: UUID, body: m.KnowledgeImport):
    query(request, set())
    return service(request).command(
        token(request), project_id, "import", body, key(request), request_id(request)
    )


def action_handler(action):
    @request_body(max_bytes=16384)
    def handle(request: Request, project_id: UUID, document_id: UUID, body: m.KnowledgeChange):
        query(request, set())
        return service(request).command(
            token(request), project_id, action, body, key(request), request_id(request), document_id
        )

    handle.__name__ = "knowledge_" + action
    return handle


@router.post(
    BASE + "/assistance",
    response_model=m.AssistanceResponse,
    responses=ERRORS,
    openapi_extra={"x-body-budget-bytes": 16384},
)
@request_body(max_bytes=16384)
def generate_assistance(request: Request, project_id: UUID, body: m.AssistanceRequest):
    query(request, set())
    return service(request).select(
        token(request),
        project_id,
        request_id(request),
        search=body.question,
        material=body.material,
        limit=3,
        assistance=body,
        key=key(request),
    )


commands = [(DOCS + "/import", import_knowledge), (BASE + "/assistance", generate_assistance)]
for action in ("submit", "review", "publish", "withdraw"):
    endpoint = action_handler(action)
    path = DOCS + "/{document_id}/" + action
    router.add_api_route(
        path,
        endpoint,
        methods=["POST"],
        response_model=m.KnowledgeCommandResponse,
        responses=ERRORS,
        openapi_extra={"x-body-budget-bytes": 16384},
    )
    commands.append((path, endpoint))


def install_knowledge(app):
    app.include_router(router, prefix="/api")
    for path, endpoint in commands:
        register_request_body(app, "POST", "/api" + path, endpoint)
