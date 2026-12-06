import base64
import binascii
from pathlib import Path
from typing import Literal
from urllib.parse import parse_qsl, unquote, urlsplit

from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="CITONG_", env_file=".env", extra="forbid", hide_input_in_errors=True
    )
    app_env: Literal["development", "test", "production"]
    database_url: SecretStr | None = None
    redis_url: SecretStr | None = None
    s3_endpoint: str | None = None
    s3_access_key: SecretStr | None = None
    s3_secret_key: SecretStr | None = None
    s3_bucket: str | None = None
    spatial_directory: Path | None = None
    spatial_extension_enabled: bool = True
    case_directory: Path | None = None
    calibration_directory: Path | None = None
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
    video_extension_enabled: bool = True
    vision_research_enabled: bool = False
    vision_concurrency: int = Field(default=1, ge=1, le=8)
    vision_timeout_seconds: int = Field(default=12, ge=1, le=45)
    vision_max_attempts: int = Field(default=2, ge=1, le=5)
    video_ffmpeg_bin: str | None = None
    video_ffprobe_bin: str | None = None
    video_max_bytes: int = Field(default=52428800, ge=1024, le=104857600)
    video_max_duration_seconds: float = Field(default=120.0, gt=0.0, le=600.0)
    video_max_frames: int = Field(default=60, ge=1, le=200)

    @model_validator(mode="after")
    def validate_authentication(self):
        if self.app_env == "production":
            if not self.auth_enabled or not self.auth_secure_cookie:
                raise ValueError("production_requires_authenticated_https")
            if not all(
                (
                    self.database_url,
                    self.redis_url,
                    self.s3_endpoint,
                    self.s3_access_key,
                    self.s3_secret_key,
                    self.s3_bucket,
                )
            ):
                raise ValueError("production_dependencies_required")
            if "video_extension_enabled" not in self.model_fields_set:
                self.video_extension_enabled = False
            if self.vision_research_enabled:
                raise ValueError("research_vision_unavailable_in_production")
            database = urlsplit(self.database_url.get_secret_value())
            dbname = unquote(database.path.removeprefix("/"))
            override = {k.lower() for k, _ in parse_qsl(database.query, keep_blank_values=True)}
            if (
                database.scheme not in {"postgresql", "postgres"}
                or not database.hostname
                or not dbname.strip()
                or "/" in dbname
                or database.fragment
                or dbname in {"postgres", "citong_dev", "template0", "template1"}
                or dbname.endswith("_test")
                or override & {"dbname", "database", "service"}
            ):
                raise ValueError("production_database_must_be_dedicated")
            if self.s3_bucket in {"citong-development", "citong-test"}:
                raise ValueError("production_bucket_must_be_dedicated")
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
