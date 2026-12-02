import pytest
from pydantic import ValidationError

from citong.settings import Settings


def test_missing_environment_fails_explicitly(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("CITONG_APP_ENV", raising=False)
    with pytest.raises(ValidationError, match="app_env"):
        Settings()


def test_unready_production_environment_is_rejected(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("CITONG_APP_ENV", "production")
    with pytest.raises(ValidationError, match="app_env"):
        Settings()
