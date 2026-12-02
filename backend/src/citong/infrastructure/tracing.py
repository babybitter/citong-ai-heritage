"""Allowlisted structured logs and explicit cross-process trace envelopes.

Trace data is correlation ONLY. It never substitutes for T036 authorization.
The formatter never reads message/args/exception text, SQL, URLs or arbitrary extras.
"""

import json
import logging
import re
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import UTC, datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.exc import SQLAlchemyError


class TraceContext(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)
    request_id: UUID
    correlation_id: UUID
    operation_id: UUID | None = None
    run_id: UUID | None = None
    attempt_id: UUID | None = None

    def job(self, *, operation_id: UUID, run_id: UUID, attempt_id: UUID):
        return TraceContext(
            request_id=self.request_id,
            correlation_id=self.correlation_id,
            operation_id=operation_id,
            run_id=run_id,
            attempt_id=attempt_id,
        )


CURRENT_TRACE = ContextVar("citong_trace", default=None)


@contextmanager
def trace_scope(context: TraceContext):
    # Revalidate to reject model_construct/copy updates and mutable caller structures.
    safe = TraceContext.model_validate_json(context.model_dump_json())
    marker = CURRENT_TRACE.set(safe)
    try:
        yield safe
    finally:
        CURRENT_TRACE.reset(marker)


class SafeFrame(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)
    module: str = Field(pattern=r"^citong(?:\.[a-zA-Z_][a-zA-Z0-9_]*)+$", max_length=128)
    function: str = Field(pattern=r"^[a-zA-Z_][a-zA-Z0-9_]*$", max_length=64)
    line: int = Field(ge=1, le=1000000)


class LogEvent(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)
    event: Literal[
        "http.completed",
        "http.failed",
        "authentication.result",
        "authentication.failure",
        "job.started",
        "job.completed",
        "job.failed",
    ]
    trace: TraceContext | None = None
    status: int | None = Field(default=None, ge=100, le=599)
    duration_ms: int | None = Field(default=None, ge=0, le=86400000)
    failure: Literal["database", "timeout", "validation", "internal"] | None = None
    frames: tuple[SafeFrame, ...] = Field(default=(), max_length=8)


class SafeJSONFormatter(logging.Formatter):
    def format(self, record):
        payload = {
            "at": datetime.fromtimestamp(record.created, UTC).isoformat(),
            "event": "unstructured.suppressed",
        }
        candidate = getattr(record, "citong_event", None)
        if isinstance(candidate, LogEvent):
            try:
                payload.update(
                    LogEvent.model_validate_json(candidate.model_dump_json()).model_dump(
                        mode="json", exclude_none=True
                    )
                )
            except ValueError:
                pass
        return json.dumps(payload, ensure_ascii=False, separators=(",", ":"))


def failure_fields(error):
    category = (
        "database"
        if isinstance(error, SQLAlchemyError)
        else "timeout"
        if isinstance(error, TimeoutError)
        else "validation"
        if isinstance(error, ValueError)
        else "internal"
    )
    frames = []
    tb = error.__traceback__
    while tb is not None and len(frames) < 8:
        module = tb.tb_frame.f_globals.get("__name__", "")
        function = tb.tb_frame.f_code.co_name
        if (
            isinstance(module, str)
            and len(module) <= 128
            and re.fullmatch(r"citong(?:\.[a-zA-Z_][a-zA-Z0-9_]*)+", module)
            and re.fullmatch(r"[a-zA-Z_][a-zA-Z0-9_]{0,63}", function)
        ):
            frames.append(SafeFrame(module=module, function=function, line=tb.tb_lineno))
        tb = tb.tb_next
    return {"failure": category, "frames": tuple(frames)}


def emit(event, *, trace=None, error=None, status=None, duration_ms=None):
    value = LogEvent(
        event=event,
        trace=trace or CURRENT_TRACE.get(),
        status=status,
        duration_ms=duration_ms,
        **(failure_fields(error) if error is not None else {}),
    )
    # Even a host-installed plain formatter sees only the already-safe JSON projection.
    logging.getLogger("citong.events").info(
        value.model_dump_json(exclude_none=True), extra={"citong_event": value}
    )


def run_traced(context: TraceContext, operation):
    """Invoke an actual supplied job callable; no queue, retry or success simulation."""
    if not all((context.operation_id, context.run_id, context.attempt_id)):
        raise ValueError("job_correlation_fields_required")
    with trace_scope(context):
        emit("job.started")
        try:
            result = operation()
        except Exception as error:
            emit("job.failed", error=error)
            raise
        emit("job.completed")
        return result
