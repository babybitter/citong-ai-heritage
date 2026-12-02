"""Explicit environment selection; no provider credentials belong to the frontend."""

import base64
import binascii
from typing import Literal
from urllib.parse import urlsplit

from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="CITONG_", env_file=".env", extra="forbid", hide_input_in_errors=True
    )
    app_env: Literal["development", "test"]
    database_url: SecretStr | None = None
    redis_url: SecretStr | None = None
    s3_endpoint: str | None = None
    s3_access_key: SecretStr | None = None
    s3_secret_key: SecretStr | None = None
    s3_bucket: str | None = None
    auth_enabled: bool = False
    auth_schema: str = "citong"
    auth_public_origin: str = "http://127.0.0.1:5173"
    auth_secure_cookie: bool = False
    auth_csrf_key: SecretStr | None = None
    auth_rate_key: SecretStr | None = None
    auth_absolute_seconds: int = Field(default=28800, ge=1, le=604800)
    auth_idle_seconds: int = Field(default=1800, ge=1, le=604800)
    auth_recent_seconds: int = Field(default=300, ge=1, le=86400)
    auth_handle_limit: int = Field(default=10, ge=1, le=1000)
    auth_handle_window: int = Field(default=900, ge=1, le=86400)
    auth_peer_limit: int = Field(default=60, ge=1, le=10000)
    auth_peer_window: int = Field(default=60, ge=1, le=86400)
    model_api_key: SecretStr | None = None

    @model_validator(mode="after")
    def validate_authentication(self):
        if not self.auth_enabled:
            return self
        from citong.infrastructure.database import validate_schema

        validate_schema(self, self.auth_schema)
        if not self.database_url:
            raise ValueError("authentication_database_required")
        if self.auth_idle_seconds > self.auth_absolute_seconds:
            raise ValueError("idle_must_not_exceed_absolute")
        parsed = urlsplit(self.auth_public_origin)
        try:
            _ = parsed.port
        except ValueError:
            raise ValueError("authentication_origin_invalid") from None
        if (
            parsed.scheme not in {"http", "https"}
            or not parsed.hostname
            or parsed.username
            or parsed.password
            or parsed.path
            or parsed.query
            or parsed.fragment
            or self.auth_public_origin != self.auth_public_origin.strip()
        ):
            raise ValueError("authentication_origin_invalid")
        if self.auth_secure_cookie != (parsed.scheme == "https"):
            raise ValueError("cookie_transport_must_match_origin")
        if not self.auth_secure_cookie and parsed.hostname not in {"localhost", "127.0.0.1", "::1"}:
            raise ValueError("insecure_cookie_requires_loopback")
        for secret in (self.auth_csrf_key, self.auth_rate_key):
            try:
                raw = base64.b64decode(secret.get_secret_value(), validate=True) if secret else b""
            except (ValueError, binascii.Error):
                raise ValueError("authentication_key_requires_base64_32_bytes") from None
            if len(raw) != 32:
                raise ValueError("authentication_key_requires_base64_32_bytes")
        if self.auth_csrf_key == self.auth_rate_key:
            raise ValueError("authentication_keys_must_differ")
        return self
