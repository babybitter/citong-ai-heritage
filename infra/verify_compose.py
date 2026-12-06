import argparse
import hashlib
import json
import uuid
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlparse, urlunparse

import psycopg
import redis
from citong.infrastructure.health import (
    dependency_health,
    object_client,
    queue_health,
    storage_health,
)
from citong.settings import Settings
from pydantic import SecretStr

ROOT = Path(__file__).resolve().parents[1]
RUNTIME = ROOT / ".runtime/infra"


def settings(environment: str) -> Settings:
    return Settings(_env_file=RUNTIME / environment / "backend-compose.env")


def _redis_probe_key(environment: str) -> str:
    return f"citong:infra:probe:{environment}"


def main() -> None:
    parser = argparse.ArgumentParser(description=(
    'Explicit container integration probes against isolated Docker Compose environments.\n'
    '\n'
    'Requires Docker Compose services (`database`, `queue`, `storage`) running from `infra/compose.yaml`\n'
    'using `.runtime/infra/<env>/backend-compose.env` (with native services on the same ports stopped).'
))
    parser.add_argument("phase", choices=["write", "read", "unavailable"])
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    state_path = RUNTIME / "compose-probe-state.json"
    if args.phase == "write":
        if state_path.exists():
            raise RuntimeError(
                "Compose probe state exists: use read or choose a new reviewed run; never silently overwrite evidence"
            )
        state = {
            environment: uuid.uuid4().hex for environment in ("development", "test")
        }
        state_path.write_text(json.dumps(state, indent=2) + "\n", encoding="utf-8")
    else:
        state = json.loads(state_path.read_text(encoding="utf-8"))

    output = {
        "at": datetime.now(timezone(timedelta(hours=8))).isoformat(),
        "phase": args.phase,
        "scope": "compose_development_and_test_only",
        "checks": [],
    }
    for environment, marker in state.items():
        config = settings(environment)
        health = dependency_health(config)
        if args.phase == "unavailable":
            expected_storage = (
                "unavailable" if environment == "development" else "ready"
            )
            assert health["storage"]["status"] == expected_storage, health
            if environment == "development":
                assert health["storage"]["code"] == "storage_connection_failed", health
            else:
                assert (
                    health["database"]["status"]
                    == health["storage"]["status"]
                    == health["queue"]["status"]
                    == "ready"
                ), health
            output["checks"].append(
                {"environment": environment, "dependencies": health, "result": "passed"}
            )
            continue

        assert (
            health["database"]["status"]
            == health["storage"]["status"]
            == health["queue"]["status"]
            == "ready"
        ), health

        payload = ("citong-compose-probe:" + marker).encode()
        key = "infrastructure-probe/" + marker + ".txt"
        with (
            psycopg.connect(config.database_url.get_secret_value()) as connection,
            connection.cursor() as cursor,
        ):
            if args.phase == "write":
                cursor.execute("CREATE SCHEMA IF NOT EXISTS citong_infra_probe")
                cursor.execute(
                    "CREATE TABLE IF NOT EXISTS citong_infra_probe.markers (environment text PRIMARY KEY, marker text NOT NULL)"
                )
                cursor.execute(
                    "INSERT INTO citong_infra_probe.markers VALUES (%s, %s)",
                    (environment, marker),
                )
            cursor.execute(
                "SELECT environment, marker FROM citong_infra_probe.markers ORDER BY environment"
            )
            rows = cursor.fetchall()
            assert rows == [(environment, marker)], (
                "Compose PostgreSQL isolation/readback mismatch"
            )

        redis_key = _redis_probe_key(environment)
        with redis.Redis.from_url(
            config.redis_url.get_secret_value(),
            socket_connect_timeout=2,
            socket_timeout=2,
            retry_on_timeout=False,
        ) as rclient:
            if args.phase == "write":
                rclient.set(redis_key, marker)
            stored_redis = rclient.get(redis_key)
            assert stored_redis == marker.encode(), (
                "Compose Redis isolation/readback mismatch"
            )
            all_probe_keys = sorted(
                k.decode("utf-8") for k in rclient.keys("citong:infra:probe:*")
            )
            assert all_probe_keys == [redis_key], (
                f"Unexpected Redis probe keys in {environment}: {all_probe_keys}"
            )
            aof_cfg = rclient.config_get("appendonly")
            assert aof_cfg.get("appendonly") == "yes", aof_cfg

        with closing(object_client(config)) as s3client:
            if args.phase == "write":
                s3client.put_object(
                    Bucket=config.s3_bucket,
                    Key=key,
                    Body=payload,
                    ContentType="text/plain",
                )
            response = s3client.get_object(Bucket=config.s3_bucket, Key=key)
            with closing(response["Body"]) as body:
                received = body.read()
            assert received == payload

        other = settings("test" if environment == "development" else "development")
        bad_s3 = config.model_copy(
            update={
                "s3_access_key": other.s3_access_key,
                "s3_secret_key": other.s3_secret_key,
            }
        )
        denied_s3 = storage_health(bad_s3)
        assert denied_s3 == {"status": "unavailable", "code": "storage_auth_denied"}, (
            denied_s3
        )
        parsed_cfg = urlparse(config.redis_url.get_secret_value())
        parsed_other = urlparse(other.redis_url.get_secret_value())
        bad_netloc = parsed_cfg.hostname or "127.0.0.1"
        if parsed_cfg.port is not None:
            bad_netloc = f"{bad_netloc}:{parsed_cfg.port}"
        if parsed_other.password is not None:
            user = parsed_cfg.username or ""
            bad_netloc = f"{user}:{parsed_other.password}@{bad_netloc}"
        bad_redis = config.model_copy(
            update={
                "redis_url": SecretStr(
                    urlunparse(parsed_cfg._replace(netloc=bad_netloc))
                )
            }
        )
        denied_redis = queue_health(bad_redis)
        assert denied_redis == {
            "status": "unavailable",
            "code": "queue_connection_or_auth_failed",
        }, denied_redis

        output["checks"].append(
            {
                "environment": environment,
                "dependencies": health,
                "postgres_rows": len(rows),
                "redis_aof": "yes",
                "redis_keys": all_probe_keys,
                "s3_payload_sha256": hashlib.sha256(received).hexdigest(),
                "cross_environment_s3_credentials": "denied",
                "cross_environment_redis_credentials": "denied",
                "result": "passed",
            }
        )

    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(
        json.dumps(output, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(json.dumps(output, ensure_ascii=False))


if __name__ == "__main__":
    main()
