"""Actual 0011 adjacency/retention and T041 package replay; no fake migration."""

from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from test_migrations import database_settings as database_settings  # noqa: PLC0414

from citong.infrastructure.database import isolated_test_schema
from citong.migrations import migrate
from citong.modules.seeding.catalog import identity
from citong.modules.seeding.repository import seed

pytestmark = pytest.mark.database
ROOT = Path(__file__).resolve().parents[2]


def test_empty_0010_0011_roundtrip_keeps_prior_metadata_and_seeds_nothing(database_settings):
    with isolated_test_schema(database_settings) as (schema, engine):
        migrate(database_settings, schema=schema, revision="0010")
        with engine.begin() as c:
            c.execute(
                text(
                    f"INSERT INTO \"{schema}\".system_metadata(key,value) VALUES ('T040-probe','SIM migration survivor')"
                )
            )
        migrate(database_settings, schema=schema, revision="0011")
        with engine.connect() as c:
            assert (
                c.execute(text(f'SELECT version_num FROM "{schema}".alembic_version')).scalar_one()
                == "0011"
            )
            for table in (
                "storage_key_epochs",
                "upload_intents",
                "upload_operations",
                "storage_objects",
                "evidence_download_grants",
            ):
                assert c.execute(text(f'SELECT count(*) FROM "{schema}".{table}')).scalar_one() == 0
        migrate(
            database_settings,
            schema=schema,
            revision="0010",
            direction="downgrade",
            allow_test_downgrade=True,
        )
        migrate(database_settings, schema=schema, revision="0011")
        with engine.connect() as c:
            assert (
                c.execute(
                    text(f"SELECT value FROM \"{schema}\".system_metadata WHERE key='T040-probe'")
                ).scalar_one()
                == "SIM migration survivor"
            )


@pytest.mark.parametrize("seed_before", [True, False])
def test_t041_real_package_apply_and_replay_across_0011(database_settings, seed_before):
    with isolated_test_schema(database_settings) as (schema, engine):
        migrate(database_settings, schema=schema, revision="0010")

        def apply():
            return seed(
                database_settings,
                repo_root=ROOT,
                schema=schema,
                target_project_id=identity("project"),
                apply=True,
            )

        old = apply() if seed_before else None
        migrate(database_settings, schema=schema, revision="0011")
        first = apply()
        assert first["status"] == ("already_applied" if seed_before else "applied")
        second = apply()
        assert (
            second["status"] == "already_applied"
            and first["result_sha256"] == second["result_sha256"]
        )
        if old:
            assert (
                old["objects"] == second["objects"]
                and old["result_sha256"] == second["result_sha256"]
            )
        with engine.connect() as c:
            assert (
                c.execute(
                    text(f'SELECT count(*) FROM "{schema}".seed_import_receipts')
                ).scalar_one()
                == 1
            )
            assert (
                c.execute(text(f'SELECT count(*) FROM "{schema}".evidence_files')).scalar_one() == 0
            )


def test_retained_key_epoch_blocks_downgrade_and_truncate(database_settings):
    with isolated_test_schema(database_settings) as (schema, engine):
        migrate(database_settings, schema=schema, revision="0011")
        with engine.begin() as c:
            c.execute(
                text(f'''INSERT INTO "{schema}".storage_key_epochs(name,epoch,active_key_id,required_key_ids,key_commitments)
                VALUES('upload',1,'k1',ARRAY['k1'],jsonb_build_object('k1',repeat('a',64)))''')
            )
        with pytest.raises(IntegrityError, match="storage_downgrade_requires_empty_history"):
            migrate(
                database_settings,
                schema=schema,
                revision="0010",
                direction="downgrade",
                allow_test_downgrade=True,
            )
        with pytest.raises(IntegrityError, match="storage_retention_required"), engine.begin() as c:
            c.execute(text(f'TRUNCATE "{schema}".storage_key_epochs'))
        with engine.connect() as c:
            assert (
                c.execute(text(f'SELECT version_num FROM "{schema}".alembic_version')).scalar_one()
                == "0011"
            )
            assert (
                c.execute(text(f'SELECT count(*) FROM "{schema}".storage_key_epochs')).scalar_one()
                == 1
            )
