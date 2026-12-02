"""Signed app-grant integrity and expiry only; never current authorization.

The HTTP service must load the authoritative row, verify the current session and
T036 resource permission before exposing any token-specific result, then repeat
permission/expiry checks while streaming. No S3 URLs are created here.
"""

import base64
import hashlib
import hmac
import json
import re
import secrets
from dataclasses import asdict, dataclass
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

from citong.modules.storage.core import SHA256, StorageFault

KEY_ID = re.compile(r"[A-Za-z0-9_-]{1,32}\Z")
NONCE = re.compile(r"[A-Za-z0-9_-]{43}\Z")
DOMAIN = b"citong-evidence-grant-v1\0"


def _utc(value):
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        raise StorageFault("DOWNLOAD_GRANT_CONTEXT_INVALID")
    return value.astimezone(UTC)


@dataclass(frozen=True)
class GrantContext:
    project_id: UUID
    account_id: UUID
    actor_subject_id: UUID
    file_id: UUID
    capture_id: UUID
    object_id: UUID
    generation: int
    sha256: str
    representation: str

    def __post_init__(self):
        ids = (
            self.project_id,
            self.account_id,
            self.actor_subject_id,
            self.file_id,
            self.capture_id,
            self.object_id,
        )
        if (
            not all(isinstance(value, UUID) for value in ids)
            or type(self.generation) is not int
            or not 0 < self.generation <= 9223372036854775807
            or not isinstance(self.sha256, str)
            or not SHA256.fullmatch(self.sha256)
            or self.representation not in {"original", "normalized", "thumbnail"}
        ):
            raise StorageFault("DOWNLOAD_GRANT_CONTEXT_INVALID")


@dataclass(frozen=True)
class GrantRecord:
    id: UUID
    context: GrantContext
    key_id: str
    nonce_sha256: str
    issued_at: datetime
    expires_at: datetime

    def __post_init__(self):
        issued, expires = _utc(self.issued_at), _utc(self.expires_at)
        if (
            not isinstance(self.id, UUID)
            or not isinstance(self.context, GrantContext)
            or not isinstance(self.key_id, str)
            or not KEY_ID.fullmatch(self.key_id)
            or not isinstance(self.nonce_sha256, str)
            or not SHA256.fullmatch(self.nonce_sha256)
            or not timedelta(0) < expires - issued <= timedelta(seconds=300)
        ):
            raise StorageFault("DOWNLOAD_GRANT_CONTEXT_INVALID")


def _key(keys, key_id):
    value = keys.get(key_id)
    if not isinstance(value, bytes) or len(value) != 32:
        raise StorageFault("DOWNLOAD_GRANT_KEY_UNAVAILABLE")
    return value


def _canonical(record):
    context = {
        name: str(value) if isinstance(value, UUID) else value
        for name, value in asdict(record.context).items()
    }
    # Generation stays an exact decimal string in cryptographic input too.
    context["generation"] = str(record.context.generation)
    document = {
        "v": "ctg1",
        "id": str(record.id),
        "context": context,
        "key_id": record.key_id,
        "nonce_sha256": record.nonce_sha256,
        "issued_at": _utc(record.issued_at).isoformat(timespec="microseconds"),
        "expires_at": _utc(record.expires_at).isoformat(timespec="microseconds"),
    }
    return json.dumps(document, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode(
        "ascii"
    )


def issue_grant(context, *, keys, active_key_id, now, lifetime_seconds=60):
    """Called only after server authority; returned raw token never enters logs/DB."""
    if type(lifetime_seconds) is not int or not 1 <= lifetime_seconds <= 300:
        raise StorageFault("DOWNLOAD_GRANT_CONTEXT_INVALID")
    issued = _utc(now)
    nonce = secrets.token_urlsafe(32)
    record = GrantRecord(
        uuid4(),
        context,
        active_key_id,
        hashlib.sha256(nonce.encode("ascii")).hexdigest(),
        issued,
        issued + timedelta(seconds=lifetime_seconds),
    )
    signature = hmac.digest(_key(keys, active_key_id), DOMAIN + _canonical(record), "sha256")
    encoded = base64.urlsafe_b64encode(signature).rstrip(b"=").decode("ascii")
    return record, f"ctg1.{record.key_id}.{record.id}.{nonce}.{encoded}"


def verify_grant(record, token, *, keys, now, current_context, revoked=False):
    """Only verifies the caller-loaded row/token/time; no permission receipt returns."""
    current = _utc(now)
    if type(revoked) is not bool or revoked:
        raise StorageFault("DOWNLOAD_GRANT_REVOKED")
    if current_context != record.context:
        raise StorageFault("DOWNLOAD_GRANT_SCOPE_MISMATCH")
    if current < _utc(record.issued_at) or current >= _utc(record.expires_at):
        raise StorageFault("DOWNLOAD_GRANT_EXPIRED")
    if not isinstance(token, str) or len(token) > 256 or not token.isascii():
        raise StorageFault("DOWNLOAD_GRANT_INVALID")
    parts = token.split(".")
    if len(parts) != 5:
        raise StorageFault("DOWNLOAD_GRANT_INVALID")
    version, key_id, identity, nonce, signature = parts
    if (
        version != "ctg1"
        or key_id != record.key_id
        or identity != str(record.id)
        or not NONCE.fullmatch(nonce)
        or not NONCE.fullmatch(signature)
        or not hmac.compare_digest(
            hashlib.sha256(nonce.encode("ascii")).hexdigest(), record.nonce_sha256
        )
    ):
        raise StorageFault("DOWNLOAD_GRANT_INVALID")
    expected = (
        base64.urlsafe_b64encode(
            hmac.digest(_key(keys, record.key_id), DOMAIN + _canonical(record), "sha256")
        )
        .rstrip(b"=")
        .decode("ascii")
    )
    if not hmac.compare_digest(signature, expected):
        raise StorageFault("DOWNLOAD_GRANT_INVALID")
