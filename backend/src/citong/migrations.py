"""Explicit migration entry point; destructive downgrades require backup evidence."""

import argparse
import hashlib
import json
from pathlib import Path

from alembic import command
from alembic.config import Config
from alembic.util import CommandError
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from citong.infrastructure.database import TEST_SCHEMA, database_engine, validate_schema
from citong.settings import Settings

BACKEND = Path(__file__).resolve().parents[2]


def migrate(
    settings,
    *,
    schema="citong",
    revision="head",
    direction="upgrade",
    backup_ref=None,
    allow_test_downgrade=False,
):
    validate_schema(settings, schema)
    if direction not in {"upgrade", "downgrade"}:
        raise ValueError("unsupported_migration_direction")
    backup_hash = None
    if direction == "downgrade":
        disposable = (
            allow_test_downgrade and settings.app_env == "test" and TEST_SCHEMA.fullmatch(schema)
        )
        if not disposable:
            path = Path(backup_ref) if backup_ref else None
            if not path or not path.is_file() or not path.stat().st_size:
                raise ValueError("downgrade_requires_existing_nonempty_backup")
            backup_hash = hashlib.sha256(path.read_bytes()).hexdigest()
    engine = database_engine(settings)
    try:
        with engine.begin() as connection:
            connection.execute(text("SET LOCAL lock_timeout = '5s'"))
            connection.execute(text("SET LOCAL statement_timeout = '30s'"))
            connection.execute(
                text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
                {"key": "citong:migration:" + schema},
            )
            connection.execute(text(f'CREATE SCHEMA IF NOT EXISTS "{schema}"'))
            connection.execute(text(f'SET LOCAL search_path TO "{schema}"'))
            config = Config(str(BACKEND / "alembic.ini"))
            config.attributes.update(connection=connection, schema=schema)
            getattr(command, direction)(config, revision)
        return {
            "status": "migrated",
            "direction": direction,
            "target": revision,
            "schema": schema,
            "backup_sha256": backup_hash,
        }
    finally:
        engine.dispose()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("direction", choices=["upgrade", "downgrade"])
    parser.add_argument("revision", nargs="?", default="head")
    parser.add_argument("--env-file", type=Path, required=True)
    parser.add_argument("--schema", default="citong")
    parser.add_argument("--backup-ref", type=Path)
    args = parser.parse_args()
    try:
        settings = Settings(_env_file=args.env_file)
        result = migrate(
            settings,
            schema=args.schema,
            revision=args.revision,
            direction=args.direction,
            backup_ref=args.backup_ref,
        )
    except (ValueError, OSError, SQLAlchemyError, CommandError) as exc:
        # Driver/validation exceptions may embed a credential-bearing URL.
        print(
            json.dumps(
                {
                    "status": "failed",
                    "error_type": type(exc).__name__,
                    "action": "check_config_and_migration; no_credentials_logged",
                }
            )
        )
        return 1
    print(json.dumps(result))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
