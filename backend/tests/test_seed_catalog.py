"""Real source-byte alignment and default-deny local importer boundaries."""

import json
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest
from pydantic import SecretStr

from citong.modules.seeding.catalog import (
    SeedError,
    identity,
    load_package,
    production_knowledge_candidates,
    validate_knowledge,
)
from citong.modules.seeding.repository import validate_target

ROOT = Path(__file__).resolve().parents[2]


def sources():
    def read(relative):
        return json.loads((ROOT / relative).read_text(encoding="utf-8"))

    return [
        read("benchmarks/minnan_heritage_rag_kb.json"),
        read("docs/deliverables/T067/legacy-knowledge-manifest.json")["records"],
        read("docs/deliverables/T068/knowledge-verification-ledger.json")["rows"],
        read("docs/deliverables/T041/preparation/legacy-mapping.json")["knowledge"],
    ]


def test_fifty_records_remain_same_quarantine_and_pilot_names_are_not_seeded():
    package = load_package(ROOT)
    data = package.data
    assert len(data["knowledge_index"]) == 50
    assert production_knowledge_candidates(package) == ()
    assert [row["name"] for row in data["pilot_candidates"]] == [
        "陈光纯故居",
        "花巷傅宅",
        "王顺兴信局旧址・奇园",
        "金鱼巷黄氏宗祠",
        "苏廷玉故居",
        "开闽三王祠",
    ]
    assert all(row["default_seed_import"] is False for row in data["pilot_candidates"])
    assert data["simulation_contract"]["execution_status"] == "not_executed"
    assert data["simulation_contract"]["contract_version"] == "T034-v3"
    assert data["simulation_contract"]["accepted_source_revision"] == "T034 frozen-v3"
    assert data["simulation_contract"]["professional_decisions_created"] == 0
    assert data["simulation_contract"]["persistent_tasks_created"] == 0
    data["knowledge_index"][0]["eligible_for_production_retrieval"] = True
    assert production_knowledge_candidates(package) == ()  # no shared mutable validated input


@pytest.mark.parametrize(
    "field,value",
    [
        ("eligible_for_production_retrieval", True),
        ("approved_revision", "forged"),
        ("publication_status", "已发布"),
    ],
)
def test_unreviewed_knowledge_upgrade_rejected(field, value):
    args = sources()
    args[2][0][field] = value
    with pytest.raises(SeedError, match="cannot_be_published"):
        validate_knowledge(*args)


def test_mismatched_or_duplicate_knowledge_identity_rejected():
    args = sources()
    args[0][1] = deepcopy(args[0][0])
    with pytest.raises(SeedError, match="identity_or_hash_mismatch"):
        validate_knowledge(*args)


def test_missing_sources_rejected_without_database(tmp_path):
    with pytest.raises(SeedError, match="source_missing"):
        load_package(tmp_path)


@pytest.mark.parametrize(
    "environment,db,host,schema,target,code",
    [
        ("production", "citong_prod", "127.0.0.1", "citong", identity("project"), "environment"),
        (
            "unknown",
            "citong_test",
            "127.0.0.1",
            "ct_test_123456abcdef",
            identity("project"),
            "environment",
        ),
        (
            "test",
            "citong_dev",
            "127.0.0.1",
            "ct_test_123456abcdef",
            identity("project"),
            "database",
        ),
        ("development", "citong_test", "127.0.0.1", "citong", identity("project"), "database"),
        (
            "test",
            "citong_test",
            "remote.example",
            "ct_test_123456abcdef",
            identity("project"),
            "local",
        ),
        ("test", "citong_test", "127.0.0.1", "citong", identity("project"), "schema"),
        ("test", "citong_test", "127.0.0.1", "ct_test_123456abcdef", uuid4(), "target"),
    ],
)
def test_wrong_or_nonowned_target_rejected(environment, db, host, schema, target, code):
    settings = SimpleNamespace(
        app_env=environment, database_url=SecretStr(f"postgresql://{host}/{db}")
    )
    with pytest.raises(SeedError, match=code):
        validate_target(settings, schema, target)


def test_local_targets_have_explicit_guard():
    settings = SimpleNamespace(
        app_env="test", database_url=SecretStr("postgresql://127.0.0.1/citong_test")
    )
    validate_target(settings, "ct_test_123456abcdef", identity("project"))


def test_driver_url_overrides_cannot_bypass_environment_guard():
    settings = SimpleNamespace(
        app_env="test",
        database_url=SecretStr(
            "postgresql://127.0.0.1/citong_test?host=remote.example&dbname=production"
        ),
    )
    with pytest.raises(SeedError, match="connection_overrides"):
        validate_target(settings, "ct_test_123456abcdef", identity("project"))
