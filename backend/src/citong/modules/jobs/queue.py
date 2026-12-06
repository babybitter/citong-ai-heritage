import json
import re
from contextlib import closing
from datetime import UTC, datetime
from uuid import UUID, uuid4

import redis

from citong.modules.identity.authentication import AuthError

NAMESPACE = re.compile(r"^[A-Za-z0-9_]{1,64}\Z")
ALLOWED_ENVELOPE_KEYS = frozenset(
    {"enqueue_id", "job_id", "project_id", "job_kind", "available_at"}
)

_PROMOTE_LUA = """
local items = redis.call('ZRANGEBYSCORE', KEYS[1], '-inf', ARGV[1], 'LIMIT', 0, tonumber(ARGV[2]))
for _, item in ipairs(items) do
  if redis.call('ZREM', KEYS[1], item) == 1 then
    redis.call('RPUSH', KEYS[2], item)
  end
end
return #items
"""


def queue_namespace(schema: str) -> str:
    if not NAMESPACE.fullmatch(schema):
        raise ValueError("invalid_queue_namespace")
    return schema


def build_envelope(
    *,
    job_id: UUID,
    project_id: UUID,
    job_kind: str,
    available_at: datetime,
    enqueue_id: UUID | None = None,
) -> dict[str, str]:
    return {
        "enqueue_id": str(enqueue_id or uuid4()),
        "job_id": str(job_id),
        "project_id": str(project_id),
        "job_kind": job_kind,
        "available_at": available_at.astimezone(UTC).isoformat(),
    }


def validate_envelope(raw: dict) -> dict[str, str]:
    if not isinstance(raw, dict) or set(raw) != ALLOWED_ENVELOPE_KEYS:
        raise ValueError("invalid_job_envelope")
    UUID(str(raw["enqueue_id"]))
    UUID(str(raw["job_id"]))
    UUID(str(raw["project_id"]))
    datetime.fromisoformat(str(raw["available_at"]))
    if not isinstance(raw["job_kind"], str) or not raw["job_kind"]:
        raise ValueError("invalid_job_kind")
    return {key: str(raw[key]) for key in sorted(ALLOWED_ENVELOPE_KEYS)}


class RedisJobQueue:
    def __init__(self, redis_url: str, schema: str = "citong"):
        if not redis_url:
            raise AuthError("JOB_UNAVAILABLE", 503)
        self.redis_url = redis_url
        self.ns = queue_namespace(schema)
        self.ready_key = f"citong:{self.ns}:jobs:ready"
        self.delayed_key = f"citong:{self.ns}:jobs:delayed"

    def _client(self):
        return redis.Redis.from_url(
            self.redis_url,
            decode_responses=True,
            socket_connect_timeout=2,
            socket_timeout=5,
            retry_on_timeout=False,
        )

    def ping(self) -> bool:
        try:
            with closing(self._client()) as client:
                return bool(client.ping())
        except (redis.RedisError, ValueError):
            raise AuthError("JOB_UNAVAILABLE", 503) from None

    def push(self, envelope: dict[str, str], *, now: datetime | None = None) -> str:
        safe = validate_envelope(envelope)
        encoded = json.dumps(safe, separators=(",", ":"), sort_keys=True)
        due = datetime.fromisoformat(safe["available_at"]).astimezone(UTC)
        current = (now or datetime.now(UTC)).astimezone(UTC)
        try:
            with closing(self._client()) as client:
                if due <= current:
                    client.rpush(self.ready_key, encoded)
                    return "ready"
                client.zadd(self.delayed_key, {encoded: due.timestamp() * 1000.0})
                return "delayed"
        except (redis.RedisError, ValueError):
            raise AuthError("JOB_UNAVAILABLE", 503) from None

    def promote_due(self, *, now: datetime | None = None, limit: int = 100) -> int:
        cutoff_ms = (now or datetime.now(UTC)).astimezone(UTC).timestamp() * 1000.0
        try:
            with closing(self._client()) as client:
                moved = client.eval(
                    _PROMOTE_LUA, 2, self.delayed_key, self.ready_key, str(cutoff_ms), str(limit)
                )
                return int(moved or 0)
        except (redis.RedisError, ValueError):
            raise AuthError("JOB_UNAVAILABLE", 503) from None

    def pop(self, *, timeout_seconds: float = 0.0) -> dict[str, str] | None:
        self.promote_due()
        try:
            with closing(self._client()) as client:
                if timeout_seconds <= 0:
                    raw = client.lpop(self.ready_key)
                else:
                    wait = max(1, min(round(timeout_seconds), 5))
                    item = client.blpop([self.ready_key], timeout=wait)
                    raw = item[1] if item else None
        except (redis.RedisError, ValueError):
            raise AuthError("JOB_UNAVAILABLE", 503) from None
        if raw is None:
            return None
        return validate_envelope(json.loads(raw))

    def depth(self) -> dict[str, int]:
        try:
            with closing(self._client()) as client:
                return {
                    "ready": int(client.llen(self.ready_key)),
                    "delayed": int(client.zcard(self.delayed_key)),
                }
        except (redis.RedisError, ValueError):
            raise AuthError("JOB_UNAVAILABLE", 503) from None

    def clear_namespace(self) -> int:
        try:
            with closing(self._client()) as client:
                keys = [self.ready_key, self.delayed_key]
                return int(client.delete(*keys))
        except (redis.RedisError, ValueError):
            return 0
