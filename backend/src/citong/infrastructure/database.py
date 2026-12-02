"""PostgreSQL connections and explicitly isolated test schemas."""

import re
import uuid
from contextlib import contextmanager

from sqlalchemy import MetaData, create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import DeclarativeBase

from citong.settings import Settings

TEST_SCHEMA = re.compile(r"ct_test_[a-f0-9]{12}\Z")


class Base(DeclarativeBase):
    metadata = MetaData(
        naming_convention={
            "ix": "ix_%(table_name)s_%(column_0_name)s",
            "uq": "uq_%(table_name)s_%(column_0_name)s",
            "ck": "ck_%(table_name)s_%(constraint_name)s",
            "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
            "pk": "pk_%(table_name)s",
        }
    )


def database_engine(settings: Settings):
    if not settings.database_url:
        raise ValueError("database_configuration_missing")
    url = make_url(settings.database_url.get_secret_value())
    if url.drivername not in {"postgresql", "postgresql+psycopg", "postgres"}:
        raise ValueError("postgresql_required")
    if settings.app_env == "test" and not (url.database or "").endswith("_test"):
        raise ValueError("test_database_name_must_end_test")
    return create_engine(
        url.set(drivername="postgresql+psycopg"),
        hide_parameters=True,
        pool_pre_ping=True,
        connect_args={"connect_timeout": 3},
    )


def validate_schema(settings: Settings, schema: str):
    if schema == "citong" and settings.app_env in {"development", "test"}:
        return
    if settings.app_env == "test" and TEST_SCHEMA.fullmatch(schema):
        return
    raise ValueError("schema_not_in_development_allowlist")


@contextmanager
def isolated_test_schema(settings: Settings):
    """Only a schema created by this context can be dropped; never a database."""
    if settings.app_env != "test":
        raise ValueError("isolated_schema_requires_test_environment")
    schema = "ct_test_" + uuid.uuid4().hex[:12]
    engine = database_engine(settings)
    created = False
    try:
        with engine.begin() as connection:
            connection.execute(text(f'CREATE SCHEMA "{schema}"'))
        created = True
        yield schema, engine
    finally:
        if created:
            if not TEST_SCHEMA.fullmatch(schema):
                raise ValueError("refuse_to_drop_unowned_schema")
            with engine.begin() as connection:
                connection.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))
        engine.dispose()
