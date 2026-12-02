"""Explicit local demo seed; defaults to a read-only dry-run."""

import argparse
import json
from pathlib import Path

from sqlalchemy.exc import SQLAlchemyError

from citong.modules.seeding.catalog import SeedError, identity
from citong.modules.seeding.repository import seed
from citong.settings import Settings


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--env-file", type=Path, required=True)
    parser.add_argument("--repo-root", type=Path, required=True)
    parser.add_argument("--schema", required=True)
    parser.add_argument("--target-project-id", default=str(identity("project")))
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    try:
        result = seed(
            Settings(_env_file=args.env_file),
            repo_root=args.repo_root,
            schema=args.schema,
            target_project_id=args.target_project_id,
            apply=args.apply,
        )
    except SeedError as error:
        print(json.dumps({"status": "rejected", "code": str(error)}))
        return 1
    except (ValueError, OSError, KeyError, SQLAlchemyError) as error:
        # Validation and driver exception strings can contain credentials/rows.
        print(json.dumps({"status": "failed", "error_type": type(error).__name__}))
        return 1
    print(json.dumps(result))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
