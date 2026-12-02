from fastapi.testclient import TestClient

from citong.main import create_app


def test_liveness_does_not_claim_unconfigured_dependencies_ready(monkeypatch):
    monkeypatch.setenv("CITONG_APP_ENV", "test")
    with TestClient(create_app()) as client:
        assert client.get("/api/health/live").json()["status"] == "ok"
        result = client.get("/api/health/ready")
        assert result.status_code == 503
        assert result.json()["status"] == "not_ready"
