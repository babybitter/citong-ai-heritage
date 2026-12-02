"""Same-origin authentication endpoints with value-free error responses."""

import json
import math
import re
from dataclasses import dataclass
from typing import Literal
from urllib.parse import urlsplit
from uuid import UUID, uuid4

from fastapi import APIRouter, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator
from sqlalchemy.exc import SQLAlchemyError
from starlette.exceptions import HTTPException
from starlette.routing import compile_path

from citong.api.contracts import (
    ERROR_CATALOG,
    AccountStatusResponse,
    ErrorResponse,
    ExpectedSecurityVersion,
    LoginResponse,
    SessionResponse,
    error_responses,
)
from citong.infrastructure.tracing import emit
from citong.modules.identity.authentication import AuthError

router = APIRouter()
PUBLIC_FIELDS = {
    "login_handle",
    "password",
    "current_password",
    "new_password",
    "expected_security_version",
    "reason",
    "status",
    "account_id",
    "project_id",
    "limit",
    "cursor",
}


def protected_path(path):
    return path.startswith("/api/") and path not in {
        "/api/health/live",
        "/api/health/ready",
        "/api/openapi.json",
    }


@dataclass(frozen=True)
class RequestBodyPolicy:
    max_bytes: int
    media_types: frozenset[str]
    streaming: bool = False


def request_body(*, max_bytes, media_types=("application/json",), streaming=False):
    """Register a trusted endpoint's payload budget, NOT its business authorization.

    Future upload handlers use streaming=True and a separately reviewed finite
    byte budget. They still share Origin/CSRF and must call the project guard.
    """
    if not 0 < max_bytes <= 1024 * 1024 * 1024:
        raise ValueError("explicit_body_budget_required")
    policy = RequestBodyPolicy(max_bytes, frozenset(media_types), streaming)

    def register(endpoint):
        endpoint.__citong_body_policy__ = policy
        return endpoint

    return register


def body_policy(request):
    if request.method in {"GET", "HEAD", "OPTIONS"}:
        return RequestBodyPolicy(0, frozenset())
    if request.url.path.startswith(("/api/auth/", "/api/accounts/")):
        return RequestBodyPolicy(
            16384,
            frozenset()
            if request.url.path == "/api/auth/logout"
            else frozenset({"application/json"}),
        )
    for method, pattern, policy in getattr(request.app.state, "request_body_policies", ()):
        if request.method == method and pattern.fullmatch(request.url.path):
            return policy
    raise AuthError("AUTH_REQUEST_POLICY_UNAVAILABLE", 503)


def register_request_body(application, method, path, endpoint):
    """Register the FULL mounted path explicitly; works with nested FastAPI routers.

    Do not introspect private router internals before routing. A missing declaration
    fails closed. Registration is application code, never a client-facing endpoint.
    """
    policy = getattr(endpoint, "__citong_body_policy__", None)
    if (
        policy is None
        or method not in {"POST", "PUT", "PATCH", "DELETE"}
        or not path.startswith("/api/")
    ):
        raise ValueError("explicit_endpoint_body_policy_required")
    pattern, _, _ = compile_path(path)
    current = list(getattr(application.state, "request_body_policies", ()))
    if any(
        existing_method == method and existing_pattern.pattern == pattern.pattern
        for existing_method, existing_pattern, _ in current
    ):
        raise ValueError("duplicate_endpoint_body_policy")
    application.state.request_body_policies = (*current, (method, pattern, policy))


def request_id(request):
    state = request.scope.setdefault("state", {})
    value = state.get("request_id", state.get("auth_request_id"))
    if not isinstance(value, UUID):
        value = uuid4()
    # Compatibility alias; T039 must reuse this same server-owned identifier.
    state["request_id"] = state["auth_request_id"] = value
    return value


def validate_json_document(body):
    def unique_pairs(items):
        value = {}
        for key, item in items:
            if key in value:
                raise ValueError("duplicate_key")
            value[key] = item
        return value

    def finite_number(value):
        result = float(value)
        if not math.isfinite(result):
            raise ValueError("nonfinite_number")
        return result

    def invalid_constant(value):
        raise ValueError("nonfinite_number")

    try:
        json.loads(
            body,
            object_pairs_hook=unique_pairs,
            parse_float=finite_number,
            parse_constant=invalid_constant,
        )
    except (ValueError, UnicodeError, RecursionError):
        raise AuthError("REQUEST_VALIDATION_FAILED", 422) from None


def cookie_name(settings):
    return "__Host-citong_session" if settings.auth_secure_cookie else "citong_dev_session"


def cookie_options(settings):
    return {"path": "/", "httponly": True, "secure": settings.auth_secure_cookie, "samesite": "lax"}


def clear_cookie(response, settings):
    response.delete_cookie(cookie_name(settings), **cookie_options(settings))


def service(request):
    instance = getattr(request.app.state, "authentication", None)
    if instance is None:
        raise AuthError("AUTH_UNAVAILABLE", 503)
    return instance


def token(request):
    settings = service(request).settings
    return request.cookies.get(cookie_name(settings))


def origin_tuple(value, *, referer=False):
    try:
        parsed = urlsplit(value)
        if (
            parsed.scheme not in {"http", "https"}
            or not parsed.hostname
            or parsed.username
            or parsed.password
            or any(character.isspace() for character in value)
            or (not referer and (parsed.path or parsed.query or parsed.fragment))
        ):
            return None
        return (
            parsed.scheme,
            parsed.hostname,
            parsed.port or (443 if parsed.scheme == "https" else 80),
        )
    except (ValueError, TypeError):
        return None


def validate_origin(request):
    settings = service(request).settings
    origins = request.headers.getlist("origin")
    referers = request.headers.getlist("referer")
    if len(origins) > 1 or len(referers) > 1:
        raise AuthError("AUTH_ORIGIN_REJECTED", 403)
    source = (
        origin_tuple(origins[0])
        if origins
        else (origin_tuple(referers[0], referer=True) if referers else None)
    )
    if source is None or source != origin_tuple(settings.auth_public_origin):
        raise AuthError("AUTH_ORIGIN_REJECTED", 403)


def peer(request):
    # Run the direct API with --no-proxy-headers. No trust is derived from headers here.
    return request.client.host if request.client else "unknown-peer"


async def error_response(request, exc):
    code = exc.code if exc.code in ERROR_CATALOG else "AUTH_INTERNAL_ERROR"
    status, message, _ = ERROR_CATALOG[code]
    response = JSONResponse(
        ErrorResponse(
            error={"code": code, "message": message}, request_id=request_id(request)
        ).model_dump(mode="json", exclude_none=True),
        status_code=status,
        headers={"Cache-Control": "no-store", "X-Request-ID": str(request_id(request))},
    )
    if exc.retry_after:
        response.headers["Retry-After"] = str(exc.retry_after)
    settings = getattr(request.app.state, "settings", None)
    if code == "AUTH_SESSION_INVALID" and settings:
        clear_cookie(response, settings)
    emit("authentication.result", status=status)
    return response


async def validation_response(request, exc):
    # An extra JSON key is attacker-controlled too: never return arbitrary loc strings.
    fields = set()
    for error in exc.errors():
        location = error.get("loc", ())
        field = location[1] if len(location) > 1 else "request"
        fields.add(field if isinstance(field, str) and field in PUBLIC_FIELDS else "request")
    response = await error_response(request, AuthError("REQUEST_VALIDATION_FAILED", 422))
    return JSONResponse(
        ErrorResponse(
            error={
                "code": "REQUEST_VALIDATION_FAILED",
                "message": "请求字段无效。",
                "fields": sorted(fields),
            },
            request_id=request_id(request),
        ).model_dump(mode="json", exclude_none=True),
        status_code=response.status_code,
        headers={"Cache-Control": "no-store", "X-Request-ID": str(request_id(request))},
    )


async def http_error_response(request, exc):
    code = {404: "HTTP_NOT_FOUND", 405: "HTTP_METHOD_NOT_ALLOWED"}.get(
        exc.status_code, "AUTH_INTERNAL_ERROR"
    )
    response = await error_response(request, AuthError(code, exc.status_code))
    if exc.status_code == 405 and exc.headers and "Allow" in exc.headers:
        response.headers["Allow"] = exc.headers["Allow"]
    return response


class AuthBoundary:
    """Bound actual receive bytes; failures never log request bodies or exception text."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or not protected_path(scope.get("path", "")):
            await self.app(scope, receive, send)
            return
        request = Request(scope)
        request_id(request)
        started = False

        async def no_cache(message):
            nonlocal started
            if message["type"] == "http.response.start":
                started = True
                headers = [
                    (key, value)
                    for key, value in message.get("headers", [])
                    if key.lower() not in {b"cache-control", b"x-request-id"}
                ]
                message = dict(
                    message,
                    headers=[
                        *headers,
                        (b"cache-control", b"no-store"),
                        (b"x-request-id", str(request_id(request)).encode("ascii")),
                    ],
                )
            await send(message)

        try:
            service(request)
            policy = body_policy(request)
            unsafe = scope["method"] not in {"GET", "HEAD", "OPTIONS"}
            if unsafe:
                validate_origin(request)
                if scope["path"] != "/api/auth/login":
                    service(request).verify_csrf(
                        token(request), request.headers.get("x-csrf-token")
                    )
                if (
                    policy.media_types
                    and request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
                    not in policy.media_types
                ):
                    raise AuthError("AUTH_CONTENT_TYPE_REJECTED", 415)
            if policy.streaming:
                received = 0

                async def stream_receive():
                    nonlocal received
                    message = await receive()
                    received += len(message.get("body", b""))
                    if received > policy.max_bytes:
                        raise AuthError("AUTH_REQUEST_TOO_LARGE", 413)
                    return message

                await self.app(scope, stream_receive, no_cache)
                return
            chunks = []
            total = 0
            while True:
                message = await receive()
                if message["type"] == "http.disconnect":
                    return
                chunk = message.get("body", b"")
                total += len(chunk)
                if total > policy.max_bytes:
                    raise AuthError("AUTH_REQUEST_TOO_LARGE", 413)
                chunks.append(chunk)
                if not message.get("more_body", False):
                    break
            consumed = False
            body = b"".join(chunks)
            if unsafe and body and "application/json" in policy.media_types:
                validate_json_document(body)

            async def bounded_receive():
                nonlocal consumed
                if not consumed:
                    consumed = True
                    return {"type": "http.request", "body": body, "more_body": False}
                return await receive()

            await self.app(scope, bounded_receive, no_cache)
        except AuthError as exc:
            response = await error_response(request, exc)
            if not started:
                await response(scope, receive, no_cache)
        except Exception as exc:  # noqa: BLE001 -- security boundary intentionally hides all exception values
            # SQLAlchemy/validation representations may embed sensitive bound values.
            emit("authentication.failure", error=exc)
            response = await error_response(
                request,
                AuthError(
                    "AUTH_UNAVAILABLE"
                    if isinstance(exc, SQLAlchemyError)
                    else "AUTH_INTERNAL_ERROR",
                    503 if isinstance(exc, SQLAlchemyError) else 500,
                ),
            )
            if not started:
                await response(scope, receive, no_cache)


class RequestModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class LoginRequest(RequestModel):
    login_handle: str = Field(min_length=3, max_length=64)
    password: SecretStr = Field(min_length=1, max_length=128)

    @field_validator("login_handle")
    @classmethod
    def canonical_handle(cls, value):
        value = value.lower()
        if not re.fullmatch(r"[a-z0-9][a-z0-9_.-]{2,63}", value):
            raise ValueError("invalid_handle")
        return value

    @field_validator("password")
    @classmethod
    def password_size(cls, value):
        if len(value.get_secret_value().encode("utf-8")) > 1024:
            raise ValueError("invalid_password_length")
        return value


class PasswordRequest(RequestModel):
    current_password: SecretStr = Field(min_length=1, max_length=128)
    new_password: SecretStr = Field(min_length=15, max_length=128)


class ManagementRequest(RequestModel):
    expected_security_version: ExpectedSecurityVersion
    reason: str = Field(min_length=1, max_length=500)

    @field_validator("reason")
    @classmethod
    def nonempty_reason(cls, value):
        if not value.strip():
            raise ValueError("reason_required")
        return value.strip()


class StatusRequest(ManagementRequest):
    status: Literal["active", "disabled"]


@router.post(
    "/auth/login",
    response_model=LoginResponse,
    responses=error_responses(401, 403, 413, 415, 422, 429, 500, 503),
    tags=["authentication"],
)
def login(payload: LoginRequest, request: Request, response: Response):
    instance = service(request)
    value, result = instance.login(
        payload.login_handle,
        payload.password.get_secret_value(),
        peer(request),
        request_id(request),
        request.cookies.get(cookie_name(instance.settings)),
    )
    response.set_cookie(
        cookie_name(instance.settings),
        value,
        max_age=instance.settings.auth_absolute_seconds,
        **cookie_options(instance.settings),
    )
    return result


@router.get(
    "/auth/session",
    response_model=SessionResponse,
    responses=error_responses(401, 413, 500, 503),
    tags=["authentication"],
)
def session(request: Request):
    return service(request).session(token(request))


@router.post(
    "/auth/logout",
    status_code=204,
    responses=error_responses(401, 403, 413, 415, 422, 500, 503),
    tags=["authentication"],
)
def logout(request: Request):
    service(request).logout(token(request), request_id(request))
    response = Response(status_code=204)
    clear_cookie(response, service(request).settings)
    return response


@router.post(
    "/auth/password",
    status_code=204,
    responses=error_responses(401, 403, 413, 415, 422, 429, 500, 503),
    tags=["authentication"],
)
def change_password(payload: PasswordRequest, request: Request):
    service(request).password(
        token(request),
        payload.current_password.get_secret_value(),
        payload.new_password.get_secret_value(),
        peer(request),
        request_id(request),
    )
    response = Response(status_code=204)
    clear_cookie(response, service(request).settings)
    return response


@router.patch(
    "/accounts/{account_id}/status",
    response_model=AccountStatusResponse,
    responses=error_responses(401, 403, 404, 409, 413, 415, 422, 500, 503),
    tags=["accounts"],
)
def set_status(account_id: UUID, payload: StatusRequest, request: Request):
    result = service(request).manage(
        token(request),
        account_id,
        int(payload.expected_security_version),
        payload.reason,
        request_id(request),
        status=payload.status,
    )
    return {**result, "security_version": str(result["security_version"])}


@router.post(
    "/accounts/{account_id}/revoke-sessions",
    status_code=204,
    responses=error_responses(401, 403, 404, 409, 413, 415, 422, 500, 503),
    tags=["accounts"],
)
def revoke_sessions(account_id: UUID, payload: ManagementRequest, request: Request):
    service(request).manage(
        token(request),
        account_id,
        int(payload.expected_security_version),
        payload.reason,
        request_id(request),
    )
    return Response(status_code=204)


def install_authentication(application):
    application.add_middleware(AuthBoundary)
    application.add_exception_handler(AuthError, error_response)
    application.add_exception_handler(RequestValidationError, validation_response)
    application.add_exception_handler(HTTPException, http_error_response)
    application.include_router(router, prefix="/api")
