"""T038 real-route contracts and PostgreSQL integration; no future endpoint mocks."""

import json
from datetime import UTC, datetime
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from pydantic import TypeAdapter, ValidationError
from sqlalchemy import text
from starlette.requests import Request
from test_authentication import auth_db as auth_db  # noqa: PLC0414
from test_authentication import client_for, headers, login
from test_authorization import add_member

from citong.api.authentication import StatusRequest, request_id
from citong.api.contracts import (
    ERROR_CATALOG,
    MAX_SAFE_INTEGER,
    MAX_VERSION,
    AccountStatusResponse,
    ErrorResponse,
    PlannedOperationPending,
    ProjectPageResponse,
    VersionString,
)
from citong.api.export_openapi import document
from citong.main import create_app
from citong.migrations import migrate
from citong.settings import Settings

PATHS = {
    "/api/projects/{project_id}/audit-events": "get",
    "/api/platform/security-audit-events": "get",
    "/api/health/live": "get",
    "/api/health/ready": "get",
    "/api/auth/login": "post",
    "/api/auth/session": "get",
    "/api/auth/logout": "post",
    "/api/auth/password": "post",
    "/api/accounts/{account_id}/status": "patch",
    "/api/accounts/{account_id}/revoke-sessions": "post",
    "/api/projects": "get",
    "/api/projects/{project_id}/capabilities": "get",
}


def assert_error(response, status, code):
    assert response.status_code == status
    body = response.json()
    ErrorResponse.model_validate(body)
    assert body["error"]["code"] == code
    assert "detail" not in body
    assert response.headers["x-request-id"] == body["request_id"]
    assert str(UUID(body["request_id"])) == body["request_id"]
    assert response.headers["cache-control"] == "no-store"
    return body


def test_foundation_operations_remain_typed_when_storage_transport_is_added():
    schema = document()
    storage_paths = {
        "/api/projects/{project_id}/uploads",
        "/api/projects/{project_id}/uploads/{upload_id}",
        "/api/projects/{project_id}/uploads/{upload_id}/content",
        "/api/projects/{project_id}/uploads/{upload_id}/confirm",
        "/api/projects/{project_id}/uploads/{upload_id}/cancel",
        "/api/projects/{project_id}/uploads/{upload_id}/cleanup",
        "/api/projects/{project_id}/evidence/{file_id}/download-grants",
        "/api/projects/{project_id}/download-grants/{grant_id}/content",
    }
    assert set(schema["paths"]) == set(PATHS) | storage_paths
    assert schema["info"]["x-contract-version"] == "T038-v1"
    assert schema["info"]["version"] == "0.2.0"
    assert schema["info"]["x-storage-contract-version"] == "T040-v1"
    assert "HTTPValidationError" not in schema["components"]["schemas"]
    assert "PlannedOperationPending" not in schema["components"]["schemas"]
    for path, method in PATHS.items():
        operation = schema["paths"][path][method]
        responses = operation["responses"]
        assert "202" not in responses
        success = responses.get("200", responses.get("204"))
        if "204" in responses:
            assert "content" not in success
        else:
            assert success["content"]["application/json"]["schema"].get("$ref")
        if not path.startswith("/api/health"):
            for status, response in responses.items():
                if int(status) >= 400:
                    assert response["content"]["application/json"]["schema"] == {
                        "$ref": "#/components/schemas/ErrorResponse"
                    }
            if method != "get" and path != "/api/auth/login":
                assert any(
                    p["name"] == "X-CSRF-Token" and p["required"] for p in operation["parameters"]
                )
    assert schema["paths"]["/api/auth/login"]["post"]["security"] == []
    assert schema["paths"]["/api/projects"]["get"]["security"] == [{"SessionCookie": []}]


@pytest.mark.parametrize("value", ["1", str(MAX_SAFE_INTEGER + 1), str(MAX_VERSION)])
def test_lossless_canonical_version(value):
    assert TypeAdapter(VersionString).validate_python(value) == value
    body = AccountStatusResponse(id=uuid4(), status="active", security_version=value).model_dump(
        mode="json"
    )
    assert body["security_version"] == value


@pytest.mark.parametrize(
    "value",
    [
        "0",
        "-1",
        "01",
        "3\n",
        " 3",
        "+3",
        "1.0",
        "1e2",
        "１２",
        str(MAX_VERSION + 1),
        1,
        MAX_SAFE_INTEGER + 1,
        True,
        1.0,
    ],
)
def test_invalid_or_numeric_output_version_rejected(value):
    with pytest.raises(ValidationError):
        TypeAdapter(VersionString).validate_python(value)


@pytest.mark.parametrize("value", [1, MAX_SAFE_INTEGER, "1", str(MAX_VERSION)])
def test_explicit_legacy_management_input_compatibility(value):
    parsed = StatusRequest(
        status="active", reason="SIM compatibility", expected_security_version=value
    )
    assert int(parsed.expected_security_version) == int(value)


@pytest.mark.parametrize(
    "value", [True, 1.0, 0, MAX_SAFE_INTEGER + 1, "01", "1\n", str(MAX_VERSION + 1)]
)
def test_legacy_compatibility_does_not_allow_lossy_or_ambiguous_input(value):
    with pytest.raises(ValidationError):
        StatusRequest(status="active", reason="SIM invalid input", expected_security_version=value)


def test_timestamps_require_timezone_and_serialize_utc():
    page = ProjectPageResponse(items=[], next_cursor=None, evaluated_at="2026-12-02T08:15:00+08:00")
    assert page.evaluated_at == datetime(2026, 12, 2, 0, 15, tzinfo=UTC)
    assert page.model_dump(mode="json")["evaluated_at"] == "2026-12-02T00:15:00Z"
    with pytest.raises(ValidationError):
        ProjectPageResponse(items=[], next_cursor=None, evaluated_at="2026-12-02T08:15:00")


@pytest.mark.parametrize("state", ["in_progress", "recovering"])
def test_processing_contract_is_an_operation_not_fake_completion(state):
    result = PlannedOperationPending(operation_id=uuid4(), state=state, retry_after_seconds=2)
    assert result.model_dump(mode="json")["state"] == state
    for changed in (
        {"state": "completed"},
        {"result": {"successful": True}},
        {"retry_after_seconds": 0},
    ):
        with pytest.raises(ValidationError):
            PlannedOperationPending.model_validate(result.model_dump() | changed)


def test_shared_request_id_reuses_trusted_state_not_client_header():
    value = uuid4()
    request = Request(
        {
            "type": "http",
            "state": {"auth_request_id": value},
            "headers": [(b"x-request-id", str(uuid4()).encode())],
        }
    )
    assert request_id(request) == value
    assert request.state.request_id == request.state.auth_request_id == value


def test_unconfigured_error_and_unknown_route_are_typed():
    with TestClient(create_app(Settings(_env_file=None, app_env="test"))) as client:
        assert_error(client.get("/api/projects"), 503, "AUTH_UNAVAILABLE")
        # Non-API route reaches Starlette 404 without authentication.
        assert_error(client.get("/not-an-api"), 404, "HTTP_NOT_FOUND")


@pytest.mark.database
def test_management_string_response_legacy_request_and_conflict_distinct_from_validation(auth_db):
    db = auth_db
    with client_for(db) as client:
        csrf = login(client, db, "admin")
        path = f"/api/accounts/{db['ids']['user']}/status"
        body = {"status": "disabled", "expected_security_version": "1", "reason": "SIM disable"}
        changed = client.patch(path, headers=headers(csrf), json=body)
        assert changed.status_code == 200
        assert changed.json()["security_version"] == "2"
        AccountStatusResponse.model_validate(changed.json())
        assert_error(
            client.patch(path, headers=headers(csrf), json=body), 409, "ACCOUNT_VERSION_CONFLICT"
        )
        bad = client.patch(
            path, headers=headers(csrf), json=body | {"expected_security_version": True}
        )
        assert_error(bad, 422, "REQUEST_VALIDATION_FAILED")
        assert "expected_security_version" in bad.json()["error"]["fields"]
        restored = client.patch(
            path,
            headers=headers(csrf),
            json=body
            | {
                "status": "active",
                "expected_security_version": 2,
            },
        )
        assert restored.status_code == 200 and restored.json()["security_version"] == "3"
        empty = client.post(
            f"/api/accounts/{db['ids']['user']}/revoke-sessions",
            headers=headers(csrf),
            json={"expected_security_version": "3", "reason": "SIM revoke"},
        )
        assert empty.status_code == 204 and empty.content == b""
        logout = client.post("/api/auth/logout", headers=headers(csrf))
        assert logout.status_code == 204 and logout.content == b""


@pytest.mark.database
def test_version_above_javascript_safe_integer_survives_real_http(auth_db):
    db = auth_db
    target = uuid4()
    with db["engine"].begin() as connection:
        connection.execute(
            text(
                f"INSERT INTO {db['ns']}.accounts (id,actor_subject_id,login_handle,display_name,security_version) VALUES (:id,:subject,'sim_large_version','SIM large version',:version)"
            ),
            {"version": MAX_SAFE_INTEGER + 2, "id": target, "subject": db["ids"]["user_subject"]},
        )
    with client_for(db) as client:
        csrf = login(client, db, "admin")
        response = client.patch(
            f"/api/accounts/{target}/status",
            headers=headers(csrf),
            json={
                "status": "disabled",
                "expected_security_version": str(MAX_SAFE_INTEGER + 2),
                "reason": "SIM large version",
            },
        )
        assert response.status_code == 200
        assert response.json()["security_version"] == str(MAX_SAFE_INTEGER + 3)


@pytest.mark.database
def test_duplicate_keys_and_nonfinite_json_fail_before_mutation(auth_db):
    db = auth_db
    with client_for(db) as client:
        csrf = login(client, db, "admin")
        path = f"/api/accounts/{db['ids']['user']}/status"
        bodies = [
            '{"status":"disabled","status":"active","expected_security_version":"1","reason":"SIM"}',
            '{"status":"disabled","expected_security_version":NaN,"reason":"SIM"}',
            '{"status":"disabled","expected_security_version":Infinity,"reason":"SIM"}',
            '{"status":"disabled","expected_security_version":1e999,"reason":"SIM"}',
        ]
        for body in bodies:
            assert_error(
                client.patch(
                    path, headers=headers(csrf) | {"Content-Type": "application/json"}, content=body
                ),
                422,
                "REQUEST_VALIDATION_FAILED",
            )
        with db["engine"].connect() as connection:
            row = connection.execute(
                text(f"SELECT status,security_version FROM {db['ns']}.accounts WHERE id=:id"),
                {"id": db["ids"]["user"]},
            ).one()
            assert row.status == "active" and row.security_version == 1


@pytest.mark.database
def test_equal_time_projects_page_in_uuid_order_and_reject_unsupported_filters(auth_db):
    db = auth_db
    migrate(db["settings"], schema=db["schema"], revision="0007")
    db["members"] = {}
    with db["engine"].begin() as connection:
        org = uuid4()
        connection.execute(
            text(
                f"INSERT INTO {db['ns']}.organizations(id,code,name) VALUES (:id,'SIM-PAGING','SIM paging')"
            ),
            {"id": org},
        )
        for suffix in ("a", "b", "c"):
            db["project_" + suffix] = uuid4()
            connection.execute(
                text(
                    f"INSERT INTO {db['ns']}.projects(id,organization_id,code,name,created_at) VALUES (:id,:org,:code,'SIM equal names','2026-12-01T00:00:00Z')"
                ),
                {"id": db["project_" + suffix], "org": org, "code": "SIM-PAGING-" + suffix},
            )
            add_member(connection, db, "user", "project_" + suffix, ["VIEWER"])
    with client_for(db) as client:
        login(client, db)
        actual, cursor, request_ids = [], None, set()
        for _ in range(3):
            response = client.get(
                "/api/projects", params={"limit": 1, **({"cursor": cursor} if cursor else {})}
            )
            assert response.status_code == 200
            body = response.json()
            ProjectPageResponse.model_validate(body)
            assert "total" not in body
            actual.extend(item["id"] for item in body["items"])
            cursor = body["next_cursor"]
            request_ids.add(response.headers["x-request-id"])
        assert cursor is None and len(request_ids) == 3
        assert actual == sorted(str(db[f"project_{suffix}"]) for suffix in ("a", "b", "c"))
        for query in ("sort=created_at", "limit=01", "limit=1.0", "limit=1&limit=2", "cursor="):
            assert_error(client.get("/api/projects?" + query), 422, "REQUEST_VALIDATION_FAILED")
        wrong = client.get("/api/projects/not-a-uuid/capabilities")
        assert_error(wrong, 422, "REQUEST_VALIDATION_FAILED")
        assert wrong.json()["error"]["fields"] == ["project_id"]


@pytest.mark.database
def test_actual_responses_remain_bare_and_errors_do_not_echo_injected_values(auth_db):
    db = auth_db
    with client_for(db) as client:
        csrf = login(client, db)
        response = client.get("/api/auth/session", headers={"X-Request-ID": str(uuid4())})
        assert set(response.json()) == {"account", "csrf_token", "absolute_expires_at"}
        assert "result" not in response.json()
        injected = "SIM_DO_NOT_ECHO_VALUE"
        result = client.post(
            "/api/auth/password",
            headers=headers(csrf),
            json={
                "current_password": injected,
                "new_password": "a" * 16,
                injected: injected,
            },
        )
        body = assert_error(result, 422, "REQUEST_VALIDATION_FAILED")
        assert body["error"]["fields"] == ["request"]
        assert injected not in json.dumps(body)
        assert_error(client.get("/api/no-such-route"), 404, "HTTP_NOT_FOUND")
        assert_error(client.get("/api/auth/login"), 405, "HTTP_METHOD_NOT_ALLOWED")
    assert (
        ERROR_CATALOG["ACCOUNT_VERSION_CONFLICT"][0]
        != ERROR_CATALOG["REQUEST_VALIDATION_FAILED"][0]
    )
