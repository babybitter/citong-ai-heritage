import json

import psycopg
import pytest
from botocore.exceptions import ClientError, EndpointConnectionError
from fastapi.testclient import TestClient

from citong.infrastructure import health
from citong.main import create_app
from citong.settings import Settings


def configured_settings():
    return Settings(
        _env_file=None,
        app_env="test",
        database_url="postgresql://probe:unit-test-password@127.0.0.1:54330/citong_test",
        s3_endpoint="http://127.0.0.1:28333",
        s3_access_key="unit-test-access",
        s3_secret_key="unit-test-secret",
        s3_bucket="citong-test",
    )


def test_unavailable_database_does_not_serialize_connection_string(monkeypatch):
    def unavailable(*args, **kwargs):
        raise psycopg.OperationalError("unit-test-password in a driver failure")

    monkeypatch.setattr(health.psycopg, "connect", unavailable)
    result = health.database_health(configured_settings())
    assert result["status"] == "unavailable"
    assert "unit-test-password" not in json.dumps(result)


@pytest.mark.parametrize(
    ("exception", "expected"),
    [
        (
            ClientError(
                {"Error": {"Code": "Forbidden"}, "ResponseMetadata": {"HTTPStatusCode": 403}},
                "HeadBucket",
            ),
            "storage_auth_denied",
        ),
        (
            ClientError(
                {"Error": {"Code": "NotFound"}, "ResponseMetadata": {"HTTPStatusCode": 404}},
                "HeadBucket",
            ),
            "storage_bucket_missing",
        ),
        (
            EndpointConnectionError(endpoint_url="http://unit-test-secret"),
            "storage_connection_failed",
        ),
    ],
)
def test_storage_diagnostics_distinguish_failure_and_close_client(monkeypatch, exception, expected):
    closed = []

    class Client:
        def head_bucket(self, **kwargs):
            raise exception

        def close(self):
            closed.append(True)

    monkeypatch.setattr(health, "object_client", lambda settings: Client())
    result = health.storage_health(configured_settings())
    assert result == {"status": "unavailable", "code": expected}
    assert "unit-test-secret" not in json.dumps(result)
    assert closed == [True]


def test_unconfigured_queue_never_claims_connected():
    assert health.queue_health(configured_settings())["status"] == "not_configured"


def test_any_dependency_failure_keeps_readiness_unavailable(monkeypatch):
    monkeypatch.setenv("CITONG_APP_ENV", "test")
    monkeypatch.setattr(
        "citong.api.health.dependency_health",
        lambda settings: {
            "database": {"status": "ready"},
            "storage": {"status": "unavailable"},
            "queue": {"status": "ready"},
        },
    )
    with TestClient(create_app()) as client:
        response = client.get("/api/health/ready")
    assert response.status_code == 503
    assert response.json()["business_ready"] is False


def test_infrastructure_success_still_does_not_claim_business_readiness(monkeypatch):
    monkeypatch.setenv("CITONG_APP_ENV", "test")
    monkeypatch.setattr(
        "citong.api.health.dependency_health",
        lambda settings: {name: {"status": "ready"} for name in ("database", "storage", "queue")},
    )
    with TestClient(create_app()) as client:
        response = client.get("/api/health/ready")
    assert response.status_code == 200
    assert response.json()["scope"] == "infrastructure_only"
    assert response.json()["business_ready"] is False
