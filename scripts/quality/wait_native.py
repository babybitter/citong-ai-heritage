"""Bounded authenticated CI preflight; never serialize credentials/driver errors."""

import argparse
import json
import os
import time
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlsplit

from citong.infrastructure.health import database_health, storage_health
from citong.settings import Settings


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--env-file", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--timeout-seconds", type=int, default=120)
    args = parser.parse_args()
    if not args.env_file.is_file() or args.output.exists():
        parser.error("Use an existing explicit test file and new evidence output")
    if not 1 <= args.timeout_seconds <= 180:
        parser.error("Preflight timeout must be between 1 and 180 seconds")
    # This is a short-lived command, never an application configuration mutation.
    for key in tuple(os.environ):
        if key.startswith("CITONG_"):
            del os.environ[key]
    try:
        settings = Settings(_env_file=args.env_file)
        database = urlsplit(settings.database_url.get_secret_value())
        storage = urlsplit(settings.s3_endpoint)
        valid = (
            settings.app_env == "test"
            and database.scheme in {"postgresql", "postgres"}
            and (database.hostname, database.port, database.path)
            == ("127.0.0.1", 54330, "/citong_test")
            and (storage.scheme, storage.hostname, storage.port)
            == ("http", "127.0.0.1", 28333)
            and settings.s3_bucket == "citong-test"
        )
    except (OSError, ValueError, TypeError, AttributeError):
        parser.error("Test configuration is invalid; details intentionally withheld")
    if not valid:
        parser.error("Only the isolated loopback native test profile is supported")
    deadline = time.monotonic() + args.timeout_seconds
    attempts = []
    passed = False
    while True:
        result = {
            "database": database_health(settings),
            "storage": storage_health(settings),
        }
        attempts.append({"at": datetime.now(UTC).isoformat(), **result})
        passed = all(item["status"] == "ready" for item in result.values())
        if passed or time.monotonic() >= deadline:
            break
        time.sleep(min(2, max(0, deadline - time.monotonic())))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(
        json.dumps(
            {
                "passed": passed,
                "scope": "Authenticated SELECT and HeadBucket only; full tests verify bytes, capacity, isolation and migrations. Redis not configured; not M2 or production readiness.",
                "attempts": attempts,
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    print("Native test authenticated preflight: " + ("PASS" if passed else "FAIL"))
    raise SystemExit(0 if passed else 1)


if __name__ == "__main__":
    main()
