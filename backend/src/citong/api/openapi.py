from fastapi.openapi.utils import get_openapi

from citong.api.authentication import cookie_name
from citong.api.contracts import API_CONTRACT_VERSION, ERROR_CATALOG
from citong.settings import Settings


def configure_openapi(application):
    def openapi():
        if application.openapi_schema is not None:
            return application.openapi_schema
        schema = get_openapi(
            title=application.title,
            version=application.version,
            description=(
                "Current implemented foundation interfaces only. T038-v1 uses lossless decimal "
                "version strings. Existing auth/project response envelopes and 204 bodies are retained. "
                "Navigation visibility is not resource authorization."
            ),
            routes=application.routes,
        )
        settings = getattr(application.state, "settings", None) or Settings(
            _env_file=None, app_env="test"
        )
        schema["info"]["x-contract-version"] = API_CONTRACT_VERSION
        schema["info"]["x-audit-contract-version"] = "T039-v1"
        schema["info"]["x-storage-contract-version"] = "T040-v1"
        schema["info"]["x-asset-contract-version"] = "T045-v1"
        schema["info"]["x-inspection-contract-version"] = "T047-v1"
        schema["info"]["x-condition-contract-version"] = "T053-v1"
        schema["info"]["x-review-contract-version"] = "T055-v1"
        schema["info"]["x-job-contract-version"] = "T050-v1"
        schema["info"]["x-sop-runtime-contract-version"] = "T087-v1"
        schema["info"]["x-sop-human-contract-version"] = "T088-v1"
        schema["info"]["x-video-extension-contract-version"] = "T100-v1"
        schema["info"]["x-compatibility"] = {
            "account_security_version_response": "canonical decimal string (changed from T035 number)",
            "account_expected_security_version_input": "decimal string; deprecated strict integer 1..9007199254740991 also accepted",
            "existing_envelopes": "auth/projects remain bare; 204 remains bodyless",
        }
        schema.setdefault("components", {})["securitySchemes"] = {
            "SessionCookie": {
                "type": "apiKey",
                "in": "cookie",
                "name": cookie_name(settings),
                "description": (
                    "Opaque server session; HttpOnly/SameSite=Lax, secure __Host- name in HTTPS "
                    "configuration. Never send a bearer token. Scheme name reflects this instance configuration."
                ),
            }
        }
        schema["x-error-catalog"] = {
            code: {"http_status": value[0], "message": value[1], "next_step": value[2]}
            for code, value in ERROR_CATALOG.items()
        }
        for path, item in schema["paths"].items():
            for method, operation in item.items():
                if method not in {"get", "post", "put", "patch", "delete", "head", "options"}:
                    continue
                public = path.startswith("/api/health/") or path == "/api/auth/login"
                operation["security"] = [] if public else [{"SessionCookie": []}]
                if path.startswith("/api/health/"):
                    continue
                if method in {"get", "head", "options"}:
                    operation["x-body-budget-bytes"] = 0
                elif path.startswith(("/api/auth/", "/api/accounts/")):
                    operation["x-body-budget-bytes"] = 16384
                elif (path, method) in getattr(application.state, "declared_body_budgets", {}):
                    operation["x-body-budget-bytes"] = application.state.declared_body_budgets[
                        path, method
                    ]
                else:
                    if "x-body-budget-bytes" not in operation:
                        operation.setdefault("x-body-policy", "explicit-endpoint-policy-required")
                operation["x-no-store"] = True
                for response in operation.get("responses", {}).values():
                    response.setdefault("headers", {}).update(
                        {
                            "Cache-Control": {
                                "schema": {"type": "string"},
                                "description": "no-store",
                            },
                            "X-Request-ID": {
                                "schema": {"type": "string", "format": "uuid"},
                                "description": "Server-generated identifier; matches error body when present.",
                            },
                        }
                    )
                if method not in {"get", "head", "options"}:
                    parameters = operation.setdefault("parameters", [])
                    parameters.append(
                        {
                            "in": "header",
                            "name": "Origin",
                            "required": False,
                            "schema": {"type": "string"},
                            "description": "A matching Origin or Referer is required. Duplicate or foreign values are rejected.",
                        }
                    )
                    if path != "/api/auth/login":
                        parameters.append(
                            {
                                "in": "header",
                                "name": "X-CSRF-Token",
                                "required": True,
                                "schema": {
                                    "type": "string",
                                    "pattern": "^[A-Za-z0-9_-]{43}$",
                                    "minLength": 43,
                                    "maxLength": 43,
                                },
                                "description": "Current session-bound CSRF value; not an authorization credential.",
                            }
                        )
                is_upload = "/uploads" in path and path.startswith("/api/projects/")
                is_download = "/download-grants/" in path and path.endswith("/content")
                if is_upload or is_download or path.endswith("/download-grants"):
                    operation["x-no-query-parameters"] = True
                    operation["x-server-integration"] = (
                        "Requires real current-context adapters; otherwise 503."
                    )
                is_asset_command = (
                    path.startswith("/api/projects/") and "/assets" in path and method == "post"
                )
                if (
                    (is_upload and method == "post")
                    or is_asset_command
                    or ("/inspection" in path and method == "post")
                    or ("/condition" in path and method == "post")
                    or ("/reviews" in path and method == "post")
                    or (
                        method == "post"
                        and (
                            any(
                                segment in path.split("/")
                                for segment in ("followups", "reports", "knowledge", "jobs")
                            )
                            or ("/sop-templates" in path and not path.endswith("/validate"))
                            or "/sop-instances" in path
                            or "/videos" in path
                            or path.endswith("/report-batches")
                        )
                    )
                ):
                    operation.setdefault("parameters", []).append(
                        {
                            "in": "header",
                            "name": "Idempotency-Key",
                            "required": True,
                            "schema": {"type": "string", "pattern": "^[!-~]{8,128}$"},
                            "description": "Exactly one opaque key. Reuse for transport retries of the same command; no secrets or personal data.",
                        }
                    )
                if is_upload and method == "put":
                    operation.setdefault("parameters", []).append(
                        {
                            "in": "header",
                            "name": "X-Upload-Version",
                            "required": True,
                            "schema": {"type": "string", "pattern": "^[1-9][0-9]{0,18}$"},
                            "description": "Canonical positive bigint version, at most 9223372036854775807; never a JSON number.",
                        }
                    )
                if "/videos/" in path and path.endswith("/content") and method == "put":
                    operation.setdefault("parameters", []).append(
                        {
                            "in": "header",
                            "name": "X-Video-Version",
                            "required": True,
                            "schema": {"type": "string", "pattern": "^[1-9][0-9]{0,18}$"},
                            "description": "Canonical positive bigint video version, at most 9223372036854775807; never a JSON number.",
                        }
                    )
                if is_download:
                    operation.setdefault("parameters", []).extend(
                        [
                            {
                                "in": "header",
                                "name": "X-Download-Token",
                                "required": True,
                                "schema": {"type": "string", "maxLength": 256},
                                "description": "Exactly one short-lived grant, bound to this session account, file/capture and generation. Never a query parameter.",
                            },
                            {
                                "in": "header",
                                "name": "Range",
                                "required": False,
                                "schema": {"type": "string", "maxLength": 100},
                                "description": "One bytes range only; multiple or unsatisfiable ranges return 416.",
                            },
                        ]
                    )
        application.openapi_schema = schema
        return schema

    application.openapi = openapi
