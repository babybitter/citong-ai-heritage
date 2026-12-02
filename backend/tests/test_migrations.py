"""Run with CITONG_TEST_ENV_FILE; tests use only owned schemas in a *_test database."""

import os

import pytest
from alembic.util import CommandError
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from citong.infrastructure.database import database_engine, isolated_test_schema
from citong.migrations import migrate
from citong.settings import Settings


@pytest.fixture
def database_settings():
    path = os.environ.get("CITONG_TEST_ENV_FILE")
    if not path:
        pytest.skip("PostgreSQL integration requires explicit CITONG_TEST_ENV_FILE")
    settings = Settings(_env_file=path)
    assert settings.app_env == "test"
    return settings


def test_test_database_guard_rejects_development_database():
    settings = Settings(
        _env_file=None, app_env="test", database_url="postgresql://127.0.0.1/citong_dev"
    )
    with pytest.raises(ValueError, match="test_database_name"):
        database_engine(settings)


def test_downgrade_requires_backup_without_touching_database():
    settings = Settings(_env_file=None, app_env="development")
    with pytest.raises(ValueError, match="downgrade_requires"):
        migrate(settings, direction="downgrade", revision="base")


@pytest.mark.database
def test_invalid_revision_stops_without_changing_prior_version(database_settings):
    with isolated_test_schema(database_settings) as (schema, engine):
        migrate(database_settings, schema=schema, revision="0001")
        with pytest.raises(CommandError):
            migrate(database_settings, schema=schema, revision="nonexistent_revision")
        with engine.connect() as connection:
            assert (
                connection.execute(
                    text(f'SELECT version_num FROM "{schema}".alembic_version')
                ).scalar_one()
                == "0001"
            )


@pytest.mark.database
def test_empty_database_upgrade_downgrade_and_schema_cleanup(database_settings):
    with isolated_test_schema(database_settings) as (schema, engine):
        migrate(database_settings, schema=schema, revision="0002")
        with engine.connect() as connection:
            assert (
                connection.execute(
                    text(f'SELECT version_num FROM "{schema}".alembic_version')
                ).scalar_one()
                == "0002"
            )
        migrate(
            database_settings,
            schema=schema,
            revision="0001",
            direction="downgrade",
            allow_test_downgrade=True,
        )
        migrate(database_settings, schema=schema, revision="0002")
    verification = database_engine(database_settings)
    try:
        with verification.connect() as connection:
            assert (
                connection.execute(
                    text("SELECT count(*) FROM pg_namespace WHERE nspname=:name"), {"name": schema}
                ).scalar_one()
                == 0
            )
    finally:
        verification.dispose()


@pytest.mark.database
def test_existing_data_survives_adjacent_upgrade_and_constraints(database_settings):
    with isolated_test_schema(database_settings) as (schema, engine):
        migrate(database_settings, schema=schema, revision="0001")
        with engine.begin() as connection:
            connection.execute(
                text(f'INSERT INTO "{schema}".system_metadata (key, value) VALUES (:key, :value)'),
                {"key": "source", "value": "T029-observed-row"},
            )
        migrate(database_settings, schema=schema, revision="0002")
        with engine.connect() as connection:
            row = connection.execute(
                text(f'SELECT key, value, updated_at FROM "{schema}".system_metadata')
            ).one()
            assert (
                row.key == "source"
                and row.value == "T029-observed-row"
                and row.updated_at is not None
            )
        with pytest.raises(IntegrityError), engine.begin() as connection:
            connection.execute(
                text(f'INSERT INTO "{schema}".system_metadata (key, value) VALUES (:key, :value)'),
                {"key": "source", "value": "duplicate"},
            )
        with pytest.raises(IntegrityError), engine.begin() as connection:
            connection.execute(
                text(f'INSERT INTO "{schema}".system_metadata (key, value) VALUES (:key, :value)'),
                {"key": " ", "value": "empty-key"},
            )
        with engine.connect() as connection:
            assert (
                connection.execute(
                    text(f'SELECT count(*) FROM "{schema}".system_metadata')
                ).scalar_one()
                == 1
            )
