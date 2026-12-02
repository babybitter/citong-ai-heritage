"""Real process boundaries and hostile log payloads; no actual queue is claimed."""

import io
import json
import logging
import os
import socket
import subprocess
import sys
import time
from uuid import UUID, uuid4

import httpx
import pytest
from fastapi.testclient import TestClient

from citong.infrastructure.tracing import (
    CURRENT_TRACE,
    LogEvent,
    SafeJSONFormatter,
    TraceContext,
    emit,
    run_traced,
    trace_scope,
)
from citong.main import create_app
from citong.settings import Settings

SECRET = "SIM_SECRET_must_never_enter_logs"


def log_capture():
    output = io.StringIO()
    handler = logging.StreamHandler(output)
    handler.setFormatter(SafeJSONFormatter())
    logger = logging.getLogger("citong.events")
    logger.addHandler(handler)
    logger.setLevel(logging.INFO)
    return logger, handler, output


def test_formatter_discards_message_args_exception_locals_and_unapproved_extras():
    record = logging.LogRecord(
        "sqlalchemy.engine",
        logging.ERROR,
        __file__,
        1,
        "password=%s query=?token=" + SECRET,
        (SECRET,),
        None,
    )
    record.headers = {"Cookie": SECRET, "Authorization": SECRET, "X-CSRF-Token": SECRET}
    record.sql_parameters = {"api_key": SECRET}
    try:
        raise RuntimeError(SECRET)
    except RuntimeError:
        record.exc_info = sys.exc_info()
    result = SafeJSONFormatter().format(record)
    assert SECRET not in result and json.loads(result)["event"] == "unstructured.suppressed"
    record.citong_event = LogEvent.model_construct(event=SECRET)
    assert SECRET not in SafeJSONFormatter().format(record)


def test_job_failure_has_ids_no_payload_and_context_is_restored():
    logger, handler, output = log_capture()
    initial = TraceContext(request_id=uuid4(), correlation_id=uuid4())
    child = initial.job(operation_id=uuid4(), run_id=uuid4(), attempt_id=uuid4())
    try:
        with trace_scope(initial):

            def actual_failure():
                raise RuntimeError(SECRET)

            with pytest.raises(RuntimeError):
                run_traced(child, actual_failure)
            assert CURRENT_TRACE.get() == initial
        assert CURRENT_TRACE.get() is None
    finally:
        logger.removeHandler(handler)
    data = [json.loads(line) for line in output.getvalue().splitlines()]
    assert [x["event"] for x in data] == ["job.started", "job.failed"]
    assert data[-1]["trace"] == child.model_dump(mode="json")
    assert SECRET not in output.getvalue() and data[-1]["failure"] == "internal"
    assert data[-1]["frames"] == [
        {
            "module": "citong.infrastructure.tracing",
            "function": "run_traced",
            "line": data[-1]["frames"][0]["line"],
        }
    ]


def test_actual_http_request_propagates_to_child_process_failure_and_next_attempt(tmp_path):
    application = create_app(Settings(_env_file=None, app_env="test"))
    envelopes = []

    @application.get("/api/health/trace-probe")
    def probe():
        envelopes.append(CURRENT_TRACE.get())
        return {"status": "SIM engineering trace"}

    # The production boundary protects every non-health path. This test-only URL
    # deliberately uses a bare ASGI app with AuthBoundary disabled by its public
    # test handler registration: exact /api/health/live override is avoided.
    @application.get("/trace-probe")
    def public_probe():
        envelopes.append(CURRENT_TRACE.get())
        return {"status": "SIM engineering trace"}

    with TestClient(application) as client:
        response = client.get(
            "/trace-probe", headers={"X-Request-ID": SECRET, "traceparent": SECRET}
        )
        assert response.status_code == 200
        request = UUID(response.headers["x-request-id"])
    parent = envelopes[-1]
    assert parent.request_id == parent.correlation_id == request
    script = tmp_path / "trace_worker.py"
    script.write_text(
        """import sys,logging,json
from citong.infrastructure.tracing import TraceContext,SafeJSONFormatter,run_traced
handler=logging.StreamHandler(sys.stdout);handler.setFormatter(SafeJSONFormatter())
logger=logging.getLogger('citong.events');logger.addHandler(handler);logger.setLevel(logging.INFO)
context=TraceContext.model_validate_json(sys.argv[1])
def operation():
 if sys.argv[2]=='fail': raise RuntimeError('SIM_SECRET_must_never_enter_logs')
 return 7
try: run_traced(context,operation)
except RuntimeError: sys.exit(9)
""",
        encoding="utf8",
    )
    run, operation = uuid4(), uuid4()
    attempts = []
    for mode in ("fail", "success"):
        context = parent.job(operation_id=operation, run_id=run, attempt_id=uuid4())
        attempts.append(context.attempt_id)
        result = subprocess.run(
            [sys.executable, str(script), context.model_dump_json(), mode],
            capture_output=True,
            text=True,
            encoding="utf8",
            check=False,
            env={**os.environ, "PYTHONIOENCODING": "utf-8"},
        )
        assert result.returncode == (9 if mode == "fail" else 0), result.stderr
        logs = [json.loads(line) for line in result.stdout.splitlines()]
        assert len(logs) == 2 and SECRET not in result.stdout + result.stderr
        assert logs[-1]["event"] == ("job.failed" if mode == "fail" else "job.completed")
        assert all(x["trace"] == context.model_dump(mode="json") for x in logs)
    assert attempts[0] != attempts[1]


def test_health_and_unknown_route_share_server_generated_id_and_safe_logging():
    logger, handler, output = log_capture()
    try:
        with TestClient(create_app(Settings(_env_file=None, app_env="test"))) as client:
            first = client.get("/api/health/live?token=" + SECRET, headers={"X-Request-ID": SECRET})
            second = client.get("/arbitrary/" + SECRET)
            assert first.status_code == 200 and second.status_code == 404
            assert first.headers["x-request-id"] != second.headers["x-request-id"]
            assert second.headers["x-request-id"] == second.json()["request_id"]
    finally:
        logger.removeHandler(handler)
    assert SECRET not in output.getvalue()
    logs = [json.loads(line) for line in output.getvalue().splitlines()]
    completed = [row for row in logs if row["event"] == "http.completed"]
    assert [row["status"] for row in completed] == [200, 404]


def test_unprotected_handler_failure_still_has_safe_error_and_no_raw_stack(caplog):
    application = create_app(Settings(_env_file=None, app_env="test"))

    @application.get("/SIM-failure")
    def failing():
        raise RuntimeError(SECRET)

    logger, handler, output = log_capture()
    try:
        with TestClient(application) as client:
            response = client.get("/SIM-failure")
            assert response.status_code == 500
            assert response.json()["error"]["code"] == "AUTH_INTERNAL_ERROR"
            assert response.headers["x-request-id"] == response.json()["request_id"]
    finally:
        logger.removeHandler(handler)
    assert SECRET not in output.getvalue()


def test_log_event_rejects_raw_payload_and_uuid_fields():
    with pytest.raises(ValueError):
        LogEvent(event="job.failed", request_body=SECRET)
    with pytest.raises(ValueError):
        TraceContext(request_id=SECRET, correlation_id=uuid4())
    with pytest.raises(ValueError):
        emit("password=" + SECRET)


def test_real_local_server_entry_suppresses_query_path_headers_and_traceback(tmp_path):
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    log = tmp_path / "safe-server.log"
    with log.open("w", encoding="utf8") as stream:
        process = subprocess.Popen(
            [sys.executable, "-m", "citong.api", "--port", str(port)],
            stdout=stream,
            stderr=stream,
            env={
                **os.environ,
                "CITONG_APP_ENV": "test",
                "CITONG_AUTH_ENABLED": "false",
                "PYTHONIOENCODING": "utf-8",
            },
        )
        try:
            with httpx.Client(trust_env=False, timeout=1) as client:
                deadline = time.monotonic() + 10
                while True:
                    try:
                        response = client.get(
                            f"http://127.0.0.1:{port}/api/health/live?token={SECRET}",
                            headers={"Cookie": SECRET, "X-Request-ID": SECRET},
                        )
                        break
                    except httpx.TransportError:
                        if process.poll() is not None or time.monotonic() > deadline:
                            pytest.fail(
                                "real server failed to become available; inspect safe-server.log"
                            )
                        time.sleep(0.05)
                assert response.status_code == 200 and UUID(response.headers["x-request-id"])
                assert client.get(f"http://127.0.0.1:{port}/unknown/{SECRET}").status_code == 404
        finally:
            process.terminate()
            process.wait(timeout=10)
    content = log.read_text(encoding="utf8")
    assert SECRET not in content
    rows = [json.loads(line) for line in content.splitlines() if line]
    assert any(row["event"] == "http.completed" and row.get("status") == 200 for row in rows)
    assert any(row["event"] == "http.completed" and row.get("status") == 404 for row in rows)
