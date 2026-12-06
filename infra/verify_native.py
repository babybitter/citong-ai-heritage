import argparse
import hashlib
import json
import uuid
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path

import psycopg
from citong.infrastructure.health import (
    dependency_health,
    object_client,
    storage_health,
)
from citong.settings import Settings

ROOT = Path(__file__).resolve().parents[1]
RUNTIME = ROOT / ".runtime/infra"


def settings(environment):
    return Settings(_env_file=RUNTIME / environment / "backend-native.env")


def main():
    parser = argparse.ArgumentParser(description=(
    "Explicit integration probes against this repository's isolated native environments.\n"
    '\n'
    'No data is deleted. `write` creates a dedicated probe schema and S3 object; `read`\n'
    'checks the same values after a separately executed restart. This is NOT container\n'
    'persistence acceptance and is never run implicitly by the unit-test suite.'
))
    parser.add_argument("phase", choices=["write", "read", "unavailable"])
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    state_path = RUNTIME / "probe-state.json"
    if args.phase == "write":
        if state_path.exists():
            raise RuntimeError(
                "Probe state exists: use read or choose a new reviewed run; never silently overwrite evidence"
            )
        state = {
            environment: uuid.uuid4().hex for environment in ("development", "test")
        }
        state_path.write_text(json.dumps(state), encoding="utf-8")
    else:
        state = json.loads(state_path.read_text(encoding="utf-8"))
    output = {
        "at": datetime.now(timezone(timedelta(hours=8))).isoformat(),
        "phase": args.phase,
        "scope": "native_development_and_test_only",
        "checks": [],
    }
    for environment, marker in state.items():
        config = settings(environment)
        health = dependency_health(config)
        if args.phase == "unavailable":
            expected = "unavailable" if environment == "development" else "ready"
            assert health["database"]["status"] == expected, health
            assert health["storage"]["status"] == expected, health
            output["checks"].append(
                {"environment": environment, "dependencies": health, "result": "passed"}
            )
            continue
        assert health["database"]["status"] == health["storage"]["status"] == "ready", (
            health
        )
        payload = ("citong-infra-probe:" + marker).encode()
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
                "Environment isolation/readback mismatch"
            )
        with closing(object_client(config)) as client:
            if args.phase == "write":
                client.put_object(
                    Bucket=config.s3_bucket,
                    Key=key,
                    Body=payload,
                    ContentType="text/plain",
                )
            response = client.get_object(Bucket=config.s3_bucket, Key=key)
            with closing(response["Body"]) as body:
                received = body.read()
            assert received == payload
        other = settings("test" if environment == "development" else "development")
        bad = config.model_copy(
            update={
                "s3_access_key": other.s3_access_key,
                "s3_secret_key": other.s3_secret_key,
            }
        )
        denied = storage_health(bad)
        assert denied == {"status": "unavailable", "code": "storage_auth_denied"}, (
            denied
        )
        output["checks"].append(
            {
                "environment": environment,
                "dependencies": health,
                "postgres_rows": len(rows),
                "s3_payload_sha256": hashlib.sha256(received).hexdigest(),
                "cross_environment_s3_credentials": "denied",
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
