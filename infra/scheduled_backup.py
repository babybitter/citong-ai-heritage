import argparse
import json
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

from citong.settings import Settings
from monitor import inbox
from recovery import backup


def main():
    p = argparse.ArgumentParser(description='One scheduled backup attempt; returns nonzero and opens an OPS alert on failure.')
    p.add_argument("--env-file", required=True, type=Path)
    p.add_argument("--destination", required=True, type=Path)
    p.add_argument("--inbox", required=True, type=Path)
    p.add_argument("--schema", default="citong")
    a = p.parse_args()
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    out = a.destination / (stamp + "-" + uuid4().hex[:8])
    try:
        result = backup(Settings(_env_file=a.env_file), a.schema, out)
    except Exception as exc:
        inbox(a.inbox, active={"backup_failed": "OPS"}, observed={"backup_failed"})
        print(json.dumps({"status": "failed", "error": type(exc).__name__}))
        return 1
    inbox(a.inbox, active={}, observed={"backup_failed"})
    print(
        json.dumps(
            {"status": "backed_up", "directory": out.name, "dump_sha256": result["dump_sha256"]}
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
