"""Operator-only seed transaction, not an HTTP authorization/activation service."""

import json
from pathlib import Path
from uuid import UUID

from alembic.script import ScriptDirectory
from alembic.util import CommandError
from sqlalchemy import text
from sqlalchemy.engine import make_url

from citong.infrastructure.database import TEST_SCHEMA, database_engine
from citong.migrations import BACKEND
from citong.modules.assets.repository import get_current_asset
from citong.modules.observations.models import AssetReference, Author, ObservationInput
from citong.modules.observations.repository import create_observation, get_revision
from citong.modules.seeding.catalog import (
    DATASET_KEY,
    DATASET_VERSION,
    SeedError,
    identity,
    load_package,
    production_knowledge_candidates,
)

ORG_CODE = "T041-ISOLATED-DEMO"
PROJECT_CODE = "T041-DEMO"
LOGIN = "t041_demo_author"
MIGRATION_DIRECTORY = BACKEND / "migrations"


def _check_schema_contract(c, ns, schema):
    heads = c.execute(text(f"SELECT version_num FROM {ns}.alembic_version")).scalars().all()
    if len(heads) != 1:
        raise SeedError("seed_schema_head_ambiguous")
    scripts = ScriptDirectory(str(MIGRATION_DIRECTORY))
    pending, visited = list(heads), set()
    try:
        while pending:
            key = pending.pop()
            if key in visited:
                continue
            revision = scripts.get_revision(key)
            if revision is None or revision.revision != key:
                raise SeedError("seed_schema_head_unknown")
            visited.add(revision.revision)
            previous = revision.down_revision
            if previous:
                pending.extend(previous if isinstance(previous, tuple) else (previous,))
    except (CommandError, KeyError, ValueError):
        raise SeedError("seed_schema_head_unknown") from None
    if "0009" not in visited:
        raise SeedError("seed_schema_requires_0009_ancestor")
    required = {
        "project_source_metadata": {
            "project_id": "uuid",
            "classification": "text",
            "source_reference": "text",
            "provenance_sha256": "text",
            "verification_reference": "text",
            "seed_dataset_key": "text",
            "created_by_account_id": "uuid",
            "created_at": "timestamp with time zone",
        },
        "seed_import_receipts": {
            "id": "uuid",
            "project_id": "uuid",
            "dataset_key": "text",
            "dataset_version": "text",
            "source_manifest_sha256": "text",
            "result_manifest": "jsonb",
            "result_sha256": "text",
            "applied_at": "timestamp with time zone",
        },
    }
    for table, columns in required.items():
        actual = dict(
            c.execute(
                text(
                    "SELECT a.attname,pg_catalog.format_type(a.atttypid,a.atttypmod) FROM pg_catalog.pg_attribute a "
                    "WHERE a.attrelid=pg_catalog.to_regclass(:relation) AND a.attnum>0 AND NOT a.attisdropped"
                ),
                {"relation": f"{schema}.{table}"},
            ).all()
        )
        if any(actual.get(column) != kind for column, kind in columns.items()):
            raise SeedError("seed_schema_contract_incomplete")
    triggers = set(
        c.execute(
            text(
                "SELECT c.relname,t.tgname FROM pg_catalog.pg_trigger t JOIN pg_catalog.pg_class c ON c.oid=t.tgrelid "
                "JOIN pg_catalog.pg_namespace n ON n.oid=c.relnamespace WHERE n.nspname=:schema AND t.tgenabled IN ('O','A')"
            ),
            {"schema": schema},
        ).all()
    )
    if (
        not {
            ("project_source_metadata", "immutable_project_source"),
            ("seed_import_receipts", "immutable_seed_receipt"),
            ("seed_import_receipts", "server_seed_receipt_hash"),
        }
        <= triggers
    ):
        raise SeedError("seed_schema_contract_incomplete")
    constraints = c.execute(
        text(
            "SELECT r.relname,k.contype,ARRAY(SELECT a.attname FROM unnest(k.conkey) WITH ORDINALITY v(num,seq) "
            "JOIN pg_catalog.pg_attribute a ON a.attrelid=k.conrelid AND a.attnum=v.num ORDER BY v.seq),"
            "target_ns.nspname,target.relname,ARRAY(SELECT a.attname FROM unnest(k.confkey) WITH ORDINALITY v(num,seq) "
            "JOIN pg_catalog.pg_attribute a ON a.attrelid=k.confrelid AND a.attnum=v.num ORDER BY v.seq) "
            "FROM pg_catalog.pg_constraint k JOIN pg_catalog.pg_class r ON r.oid=k.conrelid "
            "JOIN pg_catalog.pg_namespace n ON n.oid=r.relnamespace "
            "LEFT JOIN pg_catalog.pg_class target ON target.oid=k.confrelid "
            "LEFT JOIN pg_catalog.pg_namespace target_ns ON target_ns.oid=target.relnamespace "
            "WHERE n.nspname=:schema AND r.relname IN ('project_source_metadata','seed_import_receipts')"
        ),
        {"schema": schema},
    ).all()
    keys = {(row[0], row[1], tuple(row[2]), row[3], row[4], tuple(row[5])) for row in constraints}
    required_keys = {
        ("project_source_metadata", "p", ("project_id",), None, None, ()),
        ("project_source_metadata", "u", ("project_id", "seed_dataset_key"), None, None, ()),
        ("project_source_metadata", "f", ("project_id",), schema, "projects", ("id",)),
        ("seed_import_receipts", "p", ("id",), None, None, ()),
        ("seed_import_receipts", "u", ("project_id", "dataset_key"), None, None, ()),
        (
            "seed_import_receipts",
            "f",
            ("project_id", "dataset_key"),
            schema,
            "project_source_metadata",
            ("project_id", "seed_dataset_key"),
        ),
    }
    if not required_keys <= keys:
        raise SeedError("seed_schema_contract_incomplete")
    return heads[0]


def validate_target(settings, schema, target_project_id):
    if settings.app_env not in {"development", "test"} or not settings.database_url:
        raise SeedError("seed_environment_not_allowed")
    url = make_url(settings.database_url.get_secret_value())
    if url.drivername not in {"postgres", "postgresql", "postgresql+psycopg"}:
        raise SeedError("seed_postgresql_required")
    if url.host not in {"localhost", "127.0.0.1", "::1"}:
        raise SeedError("seed_local_environment_required")
    if url.query:
        # Driver query parameters can override host/database URL components.
        raise SeedError("seed_connection_overrides_not_allowed")
    expected_database = "citong_test" if settings.app_env == "test" else "citong_dev"
    if url.database != expected_database:
        raise SeedError("seed_database_environment_mismatch")
    if not (
        (settings.app_env == "test" and TEST_SCHEMA.fullmatch(schema))
        or (settings.app_env == "development" and schema == "citong")
    ):
        raise SeedError("seed_schema_not_allowed")
    try:
        target = UUID(str(target_project_id))
    except ValueError:
        raise SeedError("seed_target_project_mismatch") from None
    if target != identity("project"):
        raise SeedError("seed_target_project_mismatch")


def _parameters():
    return {key: identity(key) for key in ("organization", "actor", "account", "project", "member")}


def _rows(c, ns, table, where, values):
    return c.execute(
        text(f"SELECT id FROM {ns}.{table} WHERE {where} ORDER BY id FOR SHARE"), values
    ).all()


def _lock_scope(c, ns, values):
    for table, where in (
        ("accounts", "id=:account"),
        ("actor_subjects", "id=:actor"),
        ("organizations", "id=:organization"),
        ("projects", "id=:project"),
        ("project_memberships", "project_id=:project"),
        ("heritage_assets", "project_id=:project"),
        ("observations", "project_id=:project"),
    ):
        _rows(c, ns, table, where, values)


def _snapshot(c, ns, values):
    # One statement snapshot, including ALL real child rows/current versions in
    # this seed project; a receipt JSON hash alone is never replay validation.
    scopes = {
        "organizations": "id=:organization",
        "actor_subjects": "id=:actor",
        "accounts": "id=:account",
        "organization_memberships": "organization_id=:organization",
        "projects": "organization_id=:organization",
        "project_memberships": "project_id=:project",
        "membership_authorization_versions": "project_id=:project",
        "project_source_metadata": "project_id=:project",
        "heritage_places": "id=ANY(:places)",
        "heritage_assets": "project_id=:project",
        "heritage_asset_versions": "project_id=:project",
        "observations": "project_id=:project",
        "observation_versions": "project_id=:project",
        "observation_candidates": "project_id=:project",
        "conditions": "project_id=:project",
        "condition_versions": "project_id=:project",
        "evidence_files": "project_id=:project",
        "evidence_captures": "project_id=:project",
        "evidence_snapshots": "project_id=:project",
        "professional_qualifications": "actor_subject_id=:actor",
        "project_appointments": "project_id=:project",
        "resource_authorizations": "project_id=:project",
        "platform_role_grants": "account_id=:account",
    }
    expressions = []
    for table, where in scopes.items():
        expressions.append(
            f"'{table}',(SELECT coalesce(jsonb_agg(to_jsonb(r) ORDER BY to_jsonb(r)::text),"
            f"'[]'::jsonb) FROM {ns}.{table} r WHERE {where})"
        )
    return c.execute(
        text("SELECT jsonb_build_object(" + ",".join(expressions) + ")"), values
    ).scalar_one()


def _assert_empty_owned_target(c, ns, values):
    collisions = (
        ("organizations", "id=:organization OR code=:org_code"),
        ("actor_subjects", "id=:actor"),
        ("accounts", "id=:account OR login_handle=:login"),
        ("projects", "id=:project OR code=:project_code"),
        ("heritage_places", "id=ANY(:places)"),
    )
    for table, where in collisions:
        if c.execute(
            text(f"SELECT EXISTS(SELECT 1 FROM {ns}.{table} WHERE {where})"), values
        ).scalar_one():
            raise SeedError("seed_target_not_empty_or_not_owned")


def _assert_complete_snapshot(state, values, data, objects):
    counts = {
        "organizations": 1,
        "actor_subjects": 1,
        "accounts": 1,
        "organization_memberships": 1,
        "projects": 1,
        "project_memberships": 1,
        "membership_authorization_versions": 1,
        "project_source_metadata": 1,
        "heritage_places": 4,
        "heritage_assets": 12,
        "heritage_asset_versions": 12,
        "observations": 4,
        "observation_versions": 4,
    }
    if any(len(rows) != counts.get(table, 0) for table, rows in state.items()):
        raise SeedError("seed_live_data_drift")
    scenes = {row["legacy_id"] for row in data["legacy_scenes"]}
    if set(objects) != scenes:
        raise SeedError("seed_receipt_object_mapping_drift")
    expected_assets = {
        str(identity(key + ":" + kind)) for key in scenes for kind in ("site", "component", "point")
    }
    if {row["id"] for row in state["heritage_assets"]} != expected_assets:
        raise SeedError("seed_live_data_drift")
    observations = {row["code"]: row for row in state["observations"]}
    for key in scenes:
        mapped = objects[key]
        if any(
            mapped.get(kind) != str(identity(key + ":" + kind))
            for kind in ("site", "component", "point", "place")
        ):
            raise SeedError("seed_receipt_object_mapping_drift")
        row = observations.get("SIM-OBS-" + key.upper())
        if row is None or mapped.get("observation") != row["id"] or row["current_version"] != 1:
            raise SeedError("seed_receipt_object_mapping_drift")
    meta = state["project_source_metadata"][0]
    if (
        meta["classification"] != "simulated"
        or meta["project_id"] != str(values["project"])
        or meta["seed_dataset_key"] != DATASET_KEY
        or meta["provenance_sha256"] != values["source_hash"]
    ):
        raise SeedError("seed_source_scope_drift")


def _create_identities(c, ns, values):
    for statement in (
        "INSERT INTO {ns}.organizations(id,code,name) VALUES (:organization,:org_code,'SIM isolated engineering organization')",
        "INSERT INTO {ns}.actor_subjects(id,subject_kind,identity_state) VALUES (:actor,'person','unverified')",
        "INSERT INTO {ns}.accounts(id,actor_subject_id,login_handle,display_name) VALUES (:account,:actor,:login,'SIM engineering author; no real identity')",
        "INSERT INTO {ns}.organization_memberships(id,organization_id,account_id,scope_code) VALUES (:org_member,:organization,:account,'ORG_MEMBER')",
        "INSERT INTO {ns}.projects(id,organization_id,code,name) VALUES (:project,:organization,:project_code,'SIM heritage workflow demonstration')",
        "INSERT INTO {ns}.project_memberships(id,project_id,account_id) VALUES (:member,:project,:account)",
        "INSERT INTO {ns}.membership_authorization_versions(project_id,membership_id,version,account_id,status_snapshot,role_codes,changed_by_account_id,reason) VALUES (:project,:member,1,:account,'active',ARRAY['INSPECTOR'],:account,'T041 isolated engineering authorship; no field assignment')",
        "INSERT INTO {ns}.project_source_metadata(project_id,classification,source_reference,provenance_sha256,seed_dataset_key,created_by_account_id) VALUES (:project,'simulated','T041 frozen legacy source mapping; no real activation',:source_hash,:dataset,:account)",
    ):
        c.execute(text(statement.format(ns=ns)), values)


def _create_scene(c, ns, schema, values, scene):
    key = scene["legacy_id"]
    place = identity(key + ":place")
    c.execute(text(f"INSERT INTO {ns}.heritage_places(id) VALUES (:id)"), {"id": place})
    parent = None
    objects = {}
    for kind in ("site", "component", "point"):
        asset = identity(key + ":" + kind)
        code = ("SIM-" + key + "-" + kind).upper()
        c.execute(
            text(
                f"INSERT INTO {ns}.heritage_assets(id,project_id,code,kind,place_id) "
                "VALUES (:id,:project,:code,:kind,:place)"
            ),
            dict(values, id=asset, code=code, kind=kind, place=place if kind == "site" else None),
        )
        c.execute(
            text(
                f"INSERT INTO {ns}.heritage_asset_versions(project_id,asset_id,version,kind,"
                "name,status,parent_id,parent_version,parent_kind,source_kind,source_reference,"
                "changed_by_account_id,changed_by_membership_id,changed_by_authorization_version,reason) "
                "VALUES (:project,:id,1,:kind,:name,'draft',:parent,:pv,:pk,'design_fixture',"
                ":source,:account,:member,1,'T041 isolated draft; no verified field facts')"
            ),
            dict(
                values,
                id=asset,
                kind=kind,
                name=scene["proposed_demo_point_name"] + " / " + kind,
                parent=parent[0] if parent else None,
                pv=1 if parent else None,
                pk=parent[1] if parent else None,
                source=f"app.js#{scene['source_locator']}@{scene['source_sha256']}; T041 design fixture",
            ),
        )
        revision = get_current_asset(c, schema=schema, project_id=values["project"], asset_id=asset)
        if revision is None or revision.version != 1:
            raise SeedError("seed_asset_reader_mismatch")
        objects[kind] = str(asset)
        parent = asset, kind
    observed = create_observation(
        c,
        schema=schema,
        project_id=values["project"],
        code="SIM-OBS-" + key.upper(),
        data=ObservationInput(
            AssetReference(parent[0], 1, "point"),
            "用于验证页面及来源约束的模拟可见现象；尚无真实现场观察。",
            "无现场时间、真实图像绑定、材料核验、测量或专业结论。",
            "design_fixture",
            f"T041:{DATASET_KEY}:{key}; legacy layout reference only",
            None,
            "unknown",
        ),
        author=Author(values["account"], values["member"], 1),
        reason="T041 isolated observation draft; not an executed inspection",
    )
    row = get_revision(
        c,
        schema=schema,
        project_id=values["project"],
        entity="observation",
        identity=observed,
        version=1,
    )
    if row is None:
        raise SeedError("seed_observation_reader_mismatch")
    objects["observation"] = str(observed)
    objects["place"] = str(place)
    return objects


def seed(settings, *, repo_root: Path, schema: str, target_project_id, apply=False):
    """Preflight by default. Never migrates, resets credentials or accepts arbitrary projects."""
    validate_target(settings, schema, target_project_id)
    package = load_package(repo_root)
    production_knowledge_candidates(package)
    data = package.data
    values = dict(
        _parameters(),
        org_member=identity("org_member"),
        org_code=ORG_CODE,
        project_code=PROJECT_CODE,
        login=LOGIN,
        dataset=DATASET_KEY,
        source_hash=package.sha256,
        places=[identity(row["legacy_id"] + ":place") for row in data["legacy_scenes"]],
    )
    engine = database_engine(settings)
    ns = '"' + schema + '"'
    try:
        with engine.begin() as c:
            if not apply:
                c.execute(text("SET TRANSACTION READ ONLY"))
            expected_database = "citong_test" if settings.app_env == "test" else "citong_dev"
            if c.execute(text("SELECT current_database()")).scalar_one() != expected_database:
                raise SeedError("seed_actual_database_mismatch")
            c.execute(text("SET LOCAL lock_timeout='5s'"))
            c.execute(text("SET LOCAL statement_timeout='30s'"))
            _check_schema_contract(c, ns, schema)
            c.execute(
                text("SELECT pg_advisory_xact_lock(hashtextextended(:key,0))"),
                {"key": f"citong:seed:{schema}:{DATASET_KEY}:{values['project']}"},
            )
            receipt = (
                c.execute(
                    text(
                        f"SELECT * FROM {ns}.seed_import_receipts "
                        "WHERE project_id=:project AND dataset_key=:dataset"
                    ),
                    values,
                )
                .mappings()
                .one_or_none()
            )
            if receipt:
                if (
                    receipt["dataset_version"] != DATASET_VERSION
                    or receipt["source_manifest_sha256"] != package.sha256
                ):
                    raise SeedError("seed_source_version_or_manifest_conflict")
                if apply:
                    _lock_scope(c, ns, values)
                actual = _snapshot(c, ns, values)
                _assert_complete_snapshot(
                    actual, values, data, receipt["result_manifest"]["objects"]
                )
                if actual != receipt["result_manifest"]["state"]:
                    raise SeedError("seed_live_data_drift")
                return {
                    "status": "already_applied" if apply else "dry_run_already_applied",
                    "project_id": str(values["project"]),
                    "receipt_id": str(receipt["id"]),
                    "source_sha256": package.sha256,
                    "result_sha256": receipt["result_sha256"],
                    "objects": receipt["result_manifest"]["objects"],
                    "database_pid": c.execute(text("SELECT pg_backend_pid()")).scalar_one(),
                }
            _assert_empty_owned_target(c, ns, values)
            if not apply:
                return {
                    "status": "dry_run_ready",
                    "project_id": str(values["project"]),
                    "source_sha256": package.sha256,
                    "planned_assets": 12,
                    "planned_observations": 4,
                    "knowledge_quarantined": 50,
                    "approved_knowledge": 0,
                    "pilot_objects_created": 0,
                    "writes": 0,
                }
            _create_identities(c, ns, values)
            objects = {}
            for scene in data["legacy_scenes"]:
                objects[scene["legacy_id"]] = _create_scene(c, ns, schema, values, scene)
            result_manifest = {
                "objects": objects,
                "state": _snapshot(c, ns, values),
                "knowledge_index": data["knowledge_index"],
                "simulation_contract": data["simulation_contract"],
                "pilot_candidates_database_creations": 0,
            }
            _assert_complete_snapshot(result_manifest["state"], values, data, objects)
            receipt_id = identity("receipt")
            result_hash = c.execute(
                text(
                    f"INSERT INTO {ns}.seed_import_receipts(id,project_id,dataset_key,dataset_version,"
                    "source_manifest_sha256,result_manifest) "
                    "VALUES (:id,:project,:dataset,:version,:source_hash,CAST(:result AS jsonb)) "
                    "RETURNING result_sha256"
                ),
                dict(
                    values,
                    id=receipt_id,
                    version=DATASET_VERSION,
                    result=json.dumps(result_manifest),
                ),
            ).scalar_one()
            return {
                "status": "applied",
                "project_id": str(values["project"]),
                "receipt_id": str(receipt_id),
                "source_sha256": package.sha256,
                "result_sha256": result_hash,
                "objects": objects,
                "database_pid": c.execute(text("SELECT pg_backend_pid()")).scalar_one(),
            }
    finally:
        engine.dispose()


def real_point_ids(connection, *, schema, preauthorized_project_ids):
    """Origin-only filter inside an already-authorized caller transaction.

    This is not an API or a permission proof. T045/T096 must supply actual
    activation facts; T093/T103/T106 must apply their denominator/evaluation rules.
    Client-provided IDs must NEVER be passed as preauthorized IDs.
    """
    if schema != "citong" and not TEST_SCHEMA.fullmatch(schema):
        raise SeedError("seed_schema_not_allowed")
    projects = [UUID(str(value)) for value in preauthorized_project_ids]
    if not projects:
        return ()
    ns = '"' + schema + '"'
    rows = (
        connection.execute(
            text(
                f"SELECT a.id FROM {ns}.heritage_assets a "
                f"JOIN {ns}.heritage_asset_versions v ON "
                "(v.project_id,v.asset_id,v.version)=(a.project_id,a.id,a.current_version) "
                f"JOIN {ns}.project_source_metadata p ON p.project_id=a.project_id "
                f"JOIN {ns}.projects project ON project.id=a.project_id "
                f"JOIN {ns}.organizations org ON org.id=project.organization_id "
                "WHERE a.project_id=ANY(:projects) AND a.kind='point' AND v.status='active' "
                "AND v.source_kind='field_verified' AND p.classification='field_verified' "
                "AND project.status='active' AND org.status='active' ORDER BY a.id"
            ),
            {"projects": projects},
        )
        .scalars()
        .all()
    )
    return tuple(rows)
