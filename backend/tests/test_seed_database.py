"""T041 real PostgreSQL transactions; every target is an owned disposable schema."""

import hashlib
import json
import os
import shutil
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Event
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from test_heritage_assets_model import new_asset

from citong import migrations as migration_module
from citong.infrastructure.database import isolated_test_schema
from citong.migrations import migrate
from citong.modules.seeding import catalog, repository
from citong.modules.seeding.catalog import SeedError, identity
from citong.modules.seeding.repository import real_point_ids, seed
from citong.settings import Settings

ROOT = Path(__file__).resolve().parents[2]
pytestmark = pytest.mark.database


@pytest.fixture
def db():
    env = os.environ.get("CITONG_TEST_ENV_FILE")
    if not env:
        pytest.skip("Explicit isolated PostgreSQL test configuration required")
    settings = Settings(_env_file=env)
    with isolated_test_schema(settings) as (schema, engine):
        migrate(settings, schema=schema, revision="0009")
        yield settings, schema, engine


def run(db, apply=True, root=ROOT):
    settings, schema, _ = db
    return seed(
        settings, repo_root=root, schema=schema, target_project_id=identity("project"), apply=apply
    )


def counts(db):
    _, schema, engine = db
    with engine.connect() as c:
        return {
            table: c.execute(text(f'SELECT count(*) FROM "{schema}".{table}')).scalar_one()
            for table in (
                "organizations",
                "projects",
                "heritage_assets",
                "heritage_asset_versions",
                "observations",
                "observation_versions",
                "project_source_metadata",
                "seed_import_receipts",
            )
        }


def test_apply_replay_and_dry_run_use_real_rows_and_one_receipt(db):
    dry = run(db, False)
    assert dry["status"] == "dry_run_ready"
    assert all(value == 0 for value in counts(db).values())
    first = run(db)
    before = counts(db)
    second = run(db)
    assert first["status"] == "applied" and second["status"] == "already_applied"
    assert first["objects"] == second["objects"]
    assert first["result_sha256"] == second["result_sha256"]
    assert (
        before
        == counts(db)
        == {
            "organizations": 1,
            "projects": 1,
            "heritage_assets": 12,
            "heritage_asset_versions": 12,
            "observations": 4,
            "observation_versions": 4,
            "project_source_metadata": 1,
            "seed_import_receipts": 1,
        }
    )
    assert run(db, False)["status"] == "dry_run_already_applied"


def test_no_fabricated_expert_credentials_field_times_or_decisions(db):
    run(db)
    _, schema, engine = db
    ns = f'"{schema}"'
    with engine.connect() as c:
        for table in (
            "account_credentials",
            "professional_qualifications",
            "project_appointments",
            "resource_authorizations",
            "platform_role_grants",
            "evidence_files",
            "conditions",
        ):
            assert c.execute(text(f"SELECT count(*) FROM {ns}.{table}")).scalar_one() == 0
        assert (
            c.execute(text(f"SELECT identity_state FROM {ns}.actor_subjects")).scalar_one()
            == "unverified"
        )
        rows = c.execute(
            text(
                f"SELECT source_kind,observed_at,time_certainty,evidence_snapshot_id FROM {ns}.observation_versions"
            )
        ).all()
        assert len(rows) == 4 and all(
            row == ("design_fixture", None, "unknown", None) for row in rows
        )
        assets = c.execute(
            text(
                f"SELECT source_kind,status,location_verification FROM {ns}.heritage_asset_versions"
            )
        ).all()
        assert all(row == ("design_fixture", "draft", "unknown") for row in assets)
        receipt = c.execute(
            text(f"SELECT result_manifest FROM {ns}.seed_import_receipts")
        ).scalar_one()
        assert len(receipt["knowledge_index"]) == 50
        assert all(
            row["eligible_for_production_retrieval"] is False for row in receipt["knowledge_index"]
        )
        assert receipt["simulation_contract"]["execution_status"] == "not_executed"


def test_failure_after_second_scene_rolls_back_every_managed_row(db, monkeypatch):
    real = repository._create_scene
    calls = []

    def fail(*args, **kwargs):
        value = real(*args, **kwargs)
        calls.append(value)
        if len(calls) == 2:
            raise SeedError("injected_failure_after_second_scene")
        return value

    monkeypatch.setattr(repository, "_create_scene", fail)
    with pytest.raises(SeedError, match="injected"):
        run(db)
    assert len(calls) == 2 and all(value == 0 for value in counts(db).values())
    monkeypatch.setattr(repository, "_create_scene", real)
    assert run(db)["status"] == "applied"


def test_same_version_new_source_manifest_rejected_in_real_pg(db, tmp_path, monkeypatch):
    run(db)
    before = counts(db)
    for relative in catalog.PINNED:
        target = tmp_path / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(ROOT / relative, target)
    changed = tmp_path / "app.js"
    changed.write_bytes(changed.read_bytes() + b"\n// controlled same-version source change test\n")
    pins = dict(catalog.PINNED, **{"app.js": hashlib.sha256(changed.read_bytes()).hexdigest()})
    monkeypatch.setattr(
        catalog, "PINNED", pins
    )  # simulate approved source refresh without dataset version bump
    with pytest.raises(SeedError, match="manifest_conflict"):
        run(db, root=tmp_path)
    assert counts(db) == before


def test_existing_code_collision_does_not_adopt_or_mutate_other_project(db):
    _, schema, engine = db
    other = uuid4()
    with engine.begin() as c:
        c.execute(
            text(
                f"INSERT INTO \"{schema}\".organizations(id,code,name) VALUES (:id,:code,'unrelated')"
            ),
            {"id": other, "code": repository.ORG_CODE},
        )
    with pytest.raises(SeedError, match="not_empty_or_not_owned"):
        run(db)
    with engine.connect() as c:
        assert c.execute(text(f'SELECT id,name FROM "{schema}".organizations')).one() == (
            other,
            "unrelated",
        )
    assert counts(db)["projects"] == 0


def test_live_manual_revision_drift_rejects_without_overwriting_history(db):
    applied = run(db)
    _, schema, engine = db
    ns = f'"{schema}"'
    point = applied["objects"]["kaiyuan"]["point"]
    with engine.begin() as c:
        c.execute(
            text(f"UPDATE {ns}.heritage_assets SET current_version=2 WHERE id=:id"), {"id": point}
        )
        c.execute(
            text(
                f"INSERT INTO {ns}.heritage_asset_versions SELECT project_id,asset_id,2,kind,'SIM manual change',status,parent_id,parent_version,parent_kind,location_description,location_verification,recapture_requirements,source_kind,source_reference,changed_by_account_id,changed_by_membership_id,changed_by_authorization_version,changed_by_authorization_status,'manual fixture revision',clock_timestamp() FROM {ns}.heritage_asset_versions WHERE asset_id=:id AND version=1"
            ),
            {"id": point},
        )
    with pytest.raises(SeedError, match="live_data_drift"):
        run(db)
    with engine.connect() as c:
        assert (
            c.execute(
                text(f"SELECT count(*) FROM {ns}.heritage_asset_versions WHERE asset_id=:id"),
                {"id": point},
            ).scalar_one()
            == 2
        )
        assert (
            c.execute(
                text(
                    f"SELECT name FROM {ns}.heritage_asset_versions WHERE asset_id=:id AND version=2"
                ),
                {"id": point},
            ).scalar_one()
            == "SIM manual change"
        )


def test_metadata_and_receipt_cannot_be_changed_or_deleted(db):
    run(db)
    _, schema, engine = db
    for statement in (
        "UPDATE project_source_metadata SET classification='field_verified', verification_reference='forged'",
        "DELETE FROM project_source_metadata",
        "UPDATE seed_import_receipts SET source_manifest_sha256=repeat('a',64)",
        "DELETE FROM seed_import_receipts",
    ):
        with pytest.raises(IntegrityError, match="immutable"), engine.begin() as c:
            c.execute(text(f'SET LOCAL search_path TO "{schema}"'))
            c.execute(text(statement))


def test_empty_downgrade_allowed_but_populated_provenance_refuses(db):
    settings, schema, engine = db
    migrate(
        settings, schema=schema, direction="downgrade", revision="0008", allow_test_downgrade=True
    )
    migrate(settings, schema=schema, revision="0009")
    run(db)
    with pytest.raises(IntegrityError, match="requires_empty_tables"):
        migrate(
            settings,
            schema=schema,
            direction="downgrade",
            revision="0008",
            allow_test_downgrade=True,
        )
    with engine.connect() as c:
        assert (
            c.execute(text(f'SELECT version_num FROM "{schema}".alembic_version')).scalar_one()
            == "0009"
        )
    assert counts(db)["seed_import_receipts"] == 1


def test_two_connections_wait_and_then_return_one_creation(db):
    _, _schema, engine = db
    entered, release = Event(), Event()
    real = repository._create_scene
    calls = []
    owner_pid = []

    def hold(*args, **kwargs):
        result = real(*args, **kwargs)
        if not calls:
            calls.append(result)
            owner_pid.append(args[0].execute(text("SELECT pg_backend_pid()")).scalar_one())
            entered.set()
            assert release.wait(10)
        return result

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(repository, "_create_scene", hold)
        with ThreadPoolExecutor(max_workers=2) as pool:
            first = pool.submit(run, db)
            assert entered.wait(10)
            second = pool.submit(run, db)
            blocked = []
            deadline = time.monotonic() + 4
            try:
                while time.monotonic() < deadline:
                    with engine.connect() as c:
                        blocked = c.execute(
                            text(
                                "SELECT pid,pg_blocking_pids(pid) FROM pg_stat_activity WHERE datname=current_database() AND wait_event='advisory' AND :owner=ANY(pg_blocking_pids(pid)) AND query LIKE '%pg_advisory_xact_lock%'"
                            ),
                            {"owner": owner_pid[0]},
                        ).all()
                    if blocked:
                        break
                    time.sleep(0.02)
                assert blocked and not second.done()
            finally:
                release.set()
            a, b = first.result(), second.result()
    assert a["database_pid"] != b["database_pid"]
    assert any(
        pid == b["database_pid"] and a["database_pid"] in blockers for pid, blockers in blocked
    )
    assert a["status"] == "applied" and b["status"] == "already_applied"
    assert a["result_sha256"] == b["result_sha256"]
    assert counts(db)["heritage_assets"] == 12
    print(
        json.dumps(
            {
                "case": "seed_concurrency",
                "pids": [a["database_pid"], b["database_pid"]],
                "waiters_and_blockers": [list(row) for row in blocked],
            }
        )
    )


def test_default_real_scope_excludes_renamed_demo_and_unapproved_projects(db):
    applied = run(db)
    _, schema, engine = db
    ns = f'"{schema}"'
    with engine.begin() as c:
        c.execute(
            text(f"UPDATE {ns}.projects SET name='陈光纯故居' WHERE id=:id"),
            {"id": identity("project")},
        )
        assert (
            real_point_ids(c, schema=schema, preauthorized_project_ids=[identity("project")]) == ()
        )
        assert real_point_ids(c, schema=schema, preauthorized_project_ids=[]) == ()
        assert not set(
            real_point_ids(c, schema=schema, preauthorized_project_ids=[uuid4()])
        ).intersection(row["point"] for row in applied["objects"].values())


def test_original_source_or_accepted_T034_change_rejected_before_seed(db, tmp_path):
    for relative in catalog.PINNED:
        path = tmp_path / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(ROOT / relative, path)
    path = tmp_path / "docs/deliverables/T034/review-record.json"
    path.write_text('{"decision":"未通过"}', encoding="utf-8")
    with pytest.raises(SeedError, match="source_hash_mismatch"):
        run(db, root=tmp_path)
    assert all(value == 0 for value in counts(db).values())


def _source_fixture(c, ns, classification):
    """All 'field' flags here are SIM test facts, never actual professional approval."""
    project, member, place = uuid4(), uuid4(), uuid4()
    c.execute(
        text(
            f"INSERT INTO {ns}.projects(id,organization_id,code,name) VALUES (:id,:org,:code,'SIM source-scope positive/negative control')"
        ),
        {"id": project, "org": identity("organization"), "code": str(project)},
    )
    c.execute(
        text(
            f"INSERT INTO {ns}.project_memberships(id,project_id,account_id) VALUES (:id,:project,:account)"
        ),
        {"id": member, "project": project, "account": identity("account")},
    )
    c.execute(
        text(
            f"INSERT INTO {ns}.membership_authorization_versions(project_id,membership_id,version,account_id,status_snapshot,role_codes,changed_by_account_id,reason) VALUES (:project,:member,1,:account,'active',ARRAY['INSPECTOR'],:account,'SIM test only')"
        ),
        {"project": project, "member": member, "account": identity("account")},
    )
    if classification is not None:
        c.execute(
            text(
                f"INSERT INTO {ns}.project_source_metadata(project_id,classification,source_reference,provenance_sha256,verification_reference,created_by_account_id) VALUES (:project,:class,'SIM source scope control',repeat('a',64),:ref,:account)"
            ),
            {
                "project": project,
                "class": classification,
                "ref": "SIM positive control; not real approval"
                if classification == "field_verified"
                else None,
                "account": identity("account"),
            },
        )
    c.execute(text(f"INSERT INTO {ns}.heritage_places(id) VALUES (:id)"), {"id": place})
    ids = {"a": project, "account": identity("account"), "ma": member, "place": place}
    site = new_asset(c, ns, ids, "site")
    point = new_asset(
        c,
        ns,
        ids,
        "point",
        parent=site,
        status="active",
        location="SIM coordinate",
        verified="confirmed",
        recapture="SIM reproducibility text",
    )
    c.execute(
        text(f"UPDATE {ns}.heritage_assets SET current_version=2 WHERE id=:id"), {"id": point[0]}
    )
    c.execute(
        text(
            f"INSERT INTO {ns}.heritage_asset_versions SELECT project_id,asset_id,2,kind,name,status,parent_id,parent_version,parent_kind,location_description,location_verification,recapture_requirements,'field_verified','SIM source-filter positive control; not field evidence',changed_by_account_id,changed_by_membership_id,changed_by_authorization_version,changed_by_authorization_status,'SIM contract test only',clock_timestamp() FROM {ns}.heritage_asset_versions WHERE asset_id=:id AND version=1"
        ),
        {"id": point[0]},
    )
    return project, point[0]


def test_field_scope_is_explicit_with_positive_control_and_authorized_id_intersection(db):
    applied = run(db)
    _, schema, engine = db
    ns = f'"{schema}"'
    with engine.begin() as c:
        controls = [
            _source_fixture(c, ns, classification)
            for classification in (
                None,
                "unknown",
                "unverified",
                "pilot_candidate",
                "simulated",
                "field_verified",
            )
        ]
        all_projects = [project for project, _ in controls] + [identity("project")]
        eligible = real_point_ids(c, schema=schema, preauthorized_project_ids=all_projects)
        assert eligible == (controls[-1][1],)
        assert real_point_ids(c, schema=schema, preauthorized_project_ids=all_projects[:-2]) == ()
        assert not set(eligible).intersection(row["point"] for row in applied["objects"].values())
        # Field project with an unverified/design point remains excluded too.
        c.execute(
            text(f"UPDATE {ns}.projects SET status='suspended' WHERE id=:id"),
            {"id": controls[-1][0]},
        )
        assert real_point_ids(c, schema=schema, preauthorized_project_ids=all_projects) == ()


def test_raw_receipt_cannot_map_objects_from_another_project(db):
    first = run(db)
    _, schema, engine = db
    ns = f'"{schema}"'
    other = uuid4()
    with engine.begin() as c:
        c.execute(
            text(
                f"INSERT INTO {ns}.projects(id,organization_id,code,name) VALUES (:id,:org,'OTHER','SIM other')"
            ),
            {"id": other, "org": identity("organization")},
        )
        c.execute(
            text(
                f"INSERT INTO {ns}.project_source_metadata(project_id,classification,source_reference,provenance_sha256,seed_dataset_key,created_by_account_id) VALUES (:project,'simulated','SIM other source',repeat('a',64),'other.demo',:account)"
            ),
            {"project": other, "account": identity("account")},
        )
    with pytest.raises(IntegrityError, match="mapping_must_belong_to_project"), engine.begin() as c:
        c.execute(
            text(
                f"INSERT INTO {ns}.seed_import_receipts(id,project_id,dataset_key,dataset_version,source_manifest_sha256,result_manifest) VALUES (:id,:project,'other.demo','1',repeat('a',64),CAST(:result AS jsonb))"
            ),
            {
                "id": uuid4(),
                "project": other,
                "result": json.dumps({"objects": first["objects"], "state": {}}),
            },
        )
    assert counts(db)["seed_import_receipts"] == 1


def test_receipt_hash_is_server_computed_and_empty_mapping_is_rejected(db):
    run(db)
    _, schema, engine = db
    ns = f'"{schema}"'
    with engine.connect() as c:
        assert c.execute(
            text(
                f"SELECT result_sha256=encode(sha256(convert_to(result_manifest::text,'UTF8')),'hex') FROM {ns}.seed_import_receipts"
            )
        ).scalar_one()
        # This informs the migration choice; convert_to is stable, not immutable.
        volatility = c.execute(
            text("SELECT provolatile FROM pg_proc WHERE oid='convert_to(text,name)'::regprocedure")
        ).scalar_one()
        assert volatility == "s"
    with (
        pytest.raises(IntegrityError, match="requires_object_mapping_and_state"),
        engine.begin() as c,
    ):
        c.execute(
            text(
                f"INSERT INTO {ns}.seed_import_receipts(id,project_id,dataset_key,dataset_version,source_manifest_sha256,result_manifest) VALUES (:id,:project,:dataset,'1',repeat('a',64),'{{}}'::jsonb)"
            ),
            {"id": uuid4(), "project": identity("project"), "dataset": catalog.DATASET_KEY},
        )


def test_partial_seed_with_matching_receipt_is_not_accepted_as_complete(db, monkeypatch):
    original = repository._assert_complete_snapshot

    def skip_creation_check(*args):
        return None

    real_scene = repository._create_scene
    calls = []

    def only_first(c, ns, schema, values, scene):
        if calls:
            return calls[0]
        value = real_scene(c, ns, schema, values, scene)
        calls.append(value)
        return value

    monkeypatch.setattr(repository, "_assert_complete_snapshot", skip_creation_check)
    monkeypatch.setattr(repository, "_create_scene", only_first)
    run(db)  # deliberately forge a structurally partial receipt under test control
    monkeypatch.setattr(repository, "_assert_complete_snapshot", original)
    monkeypatch.setattr(repository, "_create_scene", real_scene)
    with pytest.raises(SeedError, match="live_data_drift"):
        run(db)
    assert counts(db)["heritage_assets"] == 3


def test_seed_observation_cannot_bypass_T033_geometry_or_snapshot_fk(db):
    first = run(db)
    _, schema, engine = db
    ns = f'"{schema}"'
    obs = first["objects"]["kaiyuan"]["observation"]
    with pytest.raises(IntegrityError), engine.begin() as c:
        c.execute(
            text(
                f"INSERT INTO {ns}.observation_candidates(id,project_id,observation_id,observation_version,candidate_key,origin_kind,reason,author_account_id,author_membership_id,author_authorization_version,x1,y1,x2,y2) VALUES (:id,:project,:obs,1,'FORGED','human','SIM negative',:account,:member,1,0.1,0.1,0.2,0.2)"
            ),
            {
                "id": uuid4(),
                "project": identity("project"),
                "obs": obs,
                "account": identity("account"),
                "member": identity("member"),
            },
        )
    with pytest.raises(IntegrityError), engine.begin() as c:
        c.execute(text(f"UPDATE {ns}.observations SET current_version=2 WHERE id=:id"), {"id": obs})
        c.execute(
            text(
                f"INSERT INTO {ns}.observation_versions(project_id,observation_id,version,asset_id,asset_version,asset_kind,observed_at,time_certainty,visible_description,limitations,source_kind,source_reference,evidence_snapshot_id,evidence_state,reason,author_account_id,author_membership_id,author_authorization_version,author_authorization_status) SELECT project_id,observation_id,2,asset_id,asset_version,asset_kind,observed_at,time_certainty,visible_description,limitations,source_kind,source_reference,:snap,'bound','SIM negative',author_account_id,author_membership_id,author_authorization_version,author_authorization_status FROM {ns}.observation_versions WHERE observation_id=:id AND version=1"
            ),
            {"id": obs, "snap": uuid4()},
        )
    assert counts(db)["observation_versions"] == 4


@pytest.mark.parametrize("seed_before_upgrade", [True, False])
def test_known_descendant_migration_preserves_first_apply_and_replay(
    db, tmp_path, monkeypatch, seed_before_upgrade
):
    settings, schema, _ = db
    if seed_before_upgrade:
        first = run(db)
    # An installed, known additive fixture migration, not a fabricated accepted production revision.
    temporary_backend = tmp_path / "backend"
    temporary_backend.mkdir()
    shutil.copy2(migration_module.BACKEND / "alembic.ini", temporary_backend / "alembic.ini")
    shutil.copytree(migration_module.BACKEND / "migrations", temporary_backend / "migrations")
    (temporary_backend / "migrations/versions/0010_seed_compatibility_fixture.py").write_text(
        "from alembic import op\nimport sqlalchemy as sa\nrevision='0010_seed_test'\n"
        "down_revision='0009'\nbranch_labels=None\ndepends_on=None\n"
        "def upgrade():\n    op.create_table('t041_future_fixture',sa.Column('id',sa.Integer(),primary_key=True))\n"
        "def downgrade():\n    op.drop_table('t041_future_fixture')\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(migration_module, "BACKEND", temporary_backend)
    monkeypatch.setattr(repository, "MIGRATION_DIRECTORY", temporary_backend / "migrations")
    migrate(settings, schema=schema, revision="0010_seed_test")
    result = run(db)
    assert result["status"] == ("already_applied" if seed_before_upgrade else "applied")
    if seed_before_upgrade:
        assert (
            result["objects"] == first["objects"]
            and result["result_sha256"] == first["result_sha256"]
        )
    assert run(db)["status"] == "already_applied"


def test_old_unknown_or_broken_schema_contract_fails_before_seed(db):
    settings, schema, engine = db
    migrate(
        settings, schema=schema, direction="downgrade", revision="0008", allow_test_downgrade=True
    )
    with pytest.raises(SeedError, match="requires_0009_ancestor"):
        run(db)
    migrate(settings, schema=schema, revision="0009")
    with engine.begin() as c:
        c.execute(
            text(f"UPDATE \"{schema}\".alembic_version SET version_num='not_in_installed_graph'")
        )
    with pytest.raises(SeedError, match="head_unknown"):
        run(db)
    with engine.begin() as c:
        c.execute(text(f"UPDATE \"{schema}\".alembic_version SET version_num='0009'"))
        c.execute(text(f'DROP TRIGGER immutable_seed_receipt ON "{schema}".seed_import_receipts'))
    with pytest.raises(SeedError, match="contract_incomplete"):
        run(db)
    assert all(value == 0 for value in counts(db).values())


def test_schema_contract_is_search_path_independent_but_still_rejects_missing_trigger(db):
    _, schema, engine = db
    ns = f'"{schema}"'
    with engine.begin() as c:
        assert repository._check_schema_contract(c, ns, schema) == "0009"
        c.execute(text(f"SET LOCAL search_path TO {ns},pg_catalog"))
        assert repository._check_schema_contract(c, ns, schema) == "0009"
        c.execute(text(f"DROP TRIGGER immutable_seed_receipt ON {ns}.seed_import_receipts"))
        with pytest.raises(SeedError, match="contract_incomplete"):
            repository._check_schema_contract(c, ns, schema)
    assert all(value == 0 for value in counts(db).values())


def test_schema_contract_checks_exact_fk_referenced_columns_under_changed_search_path(db):
    _, schema, engine = db
    ns = f'"{schema}"'
    with engine.begin() as c:
        c.execute(text(f"SET LOCAL search_path TO {ns},pg_catalog"))
        fk = c.execute(
            text(
                "SELECT conname FROM pg_catalog.pg_constraint WHERE conrelid=pg_catalog.to_regclass(:table) AND contype='f'"
            ),
            {"table": schema + ".seed_import_receipts"},
        ).scalar_one()
        c.execute(
            text(
                f"ALTER TABLE {ns}.seed_import_receipts DROP CONSTRAINT "
                + c.dialect.identifier_preparer.quote(fk)
            )
        )
        c.execute(
            text(
                f"ALTER TABLE {ns}.project_source_metadata ADD UNIQUE(project_id,source_reference)"
            )
        )
        c.execute(
            text(
                f"ALTER TABLE {ns}.seed_import_receipts ADD FOREIGN KEY(project_id,dataset_key) REFERENCES {ns}.project_source_metadata(project_id,source_reference)"
            )
        )
        with pytest.raises(SeedError, match="contract_incomplete"):
            repository._check_schema_contract(c, ns, schema)
    assert all(value == 0 for value in counts(db).values())
