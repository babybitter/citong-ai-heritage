"""One server-owned request ID around all HTTP paths, including health and failures."""

import time

from starlette.requests import Request

from citong.api.authentication import error_response, request_id
from citong.infrastructure.tracing import TraceContext, emit, trace_scope
from citong.modules.identity.authentication import AuthError


class TraceBoundary:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        request = Request(scope)
        identity = request_id(request)
        context = TraceContext(request_id=identity, correlation_id=identity)
        started = time.monotonic()
        status = None

        async def traced_send(message):
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
                headers = [
                    (k, v) for k, v in message.get("headers", []) if k.lower() != b"x-request-id"
                ]
                message = {
                    **message,
                    "headers": [*headers, (b"x-request-id", str(identity).encode("ascii"))],
                }
            await send(message)

        with trace_scope(context):
            try:
                await self.app(scope, receive, traced_send)
            except Exception as error:  # noqa: BLE001 -- outer HTTP boundary never emits raw exception values
                emit("http.failed", error=error, status=500)
                if status is None:
                    response = await error_response(request, AuthError("AUTH_INTERNAL_ERROR", 500))
                    await response(scope, receive, traced_send)
                # If a response already started, close the stream. Never send an error
                # envelope as another body chunk or log the exception representation.
                else:
                    raise RuntimeError("http_stream_interrupted") from None
            finally:
                emit(
                    "http.completed",
                    status=status,
                    duration_ms=min(86400000, int((time.monotonic() - started) * 1000)),
                )
