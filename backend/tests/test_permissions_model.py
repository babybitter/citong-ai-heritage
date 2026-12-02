"""Actual PostgreSQL constraints and concurrency, never SQLite or sequential mocks."""

import hashlib
import json
import os
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from citong.infrastructure.database import isolated_test_schema
from citong.migrations import migrate
from citong.modules.identity.models import (
    AuthorizationVersionConflict,
    MembershipStatus,
    ProjectRole,
)
from citong.modules.identity.repository import active_role_bindings, persist_authorization_change
from citong.settings import Settings

pytestmark = pytest.mark.database


@pytest.fixture
def permission_database():
    env_file = os.environ.get("CITONG_TEST_ENV_FILE")
    if not env_file:
        pytest.skip("Permission integration requires explicit PostgreSQL CITONG_TEST_ENV_FILE")
    settings = Settings(_env_file=env_file)
    assert settings.app_env == "test"
    with isolated_test_schema(settings) as (schema, engine):
        migrate(settings, schema=schema, revision="0003")
        ids = {
            key: uuid4()
            for key in (
                "org_a",
                "org_b",
                "person",
                "manager_person",
                "service",
                "account",
                "second_account",
                "manager",
                "service_account",
                "project_a",
                "project_b",
                "member_a",
                "member_b",
            )
        }
        ns = '"' + schema + '"'
        with engine.begin() as connection:
            # All names are qualified. No SET search_path: exercises trigger binding.
            assert schema not in connection.exec_driver_sql("SHOW search_path").scalar_one()
            for key, code in [("org_a", "SIM-ORG-A"), ("org_b", "SIM-ORG-B")]:
                connection.execute(
                    text(f"INSERT INTO {ns}.organizations (id,code,name) VALUES (:id,:code,:code)"),
                    {"id": ids[key], "code": code},
                )
            for key, kind in [
                ("person", "person"),
                ("manager_person", "person"),
                ("service", "service"),
            ]:
                connection.execute(
                    text(f"INSERT INTO {ns}.actor_subjects (id,subject_kind) VALUES (:id,:kind)"),
                    {"id": ids[key], "kind": kind},
                )
            for key, subject in [
                ("account", "person"),
                ("second_account", "person"),
                ("manager", "manager_person"),
                ("service_account", "service"),
            ]:
                connection.execute(
                    text(
                        f"INSERT INTO {ns}.accounts (id,actor_subject_id,login_handle,display_name) VALUES (:id,:subject,:name,:name)"
                    ),
                    {"id": ids[key], "subject": ids[subject], "name": "sim_" + key},
                )
            connection.execute(
                text(
                    f"INSERT INTO {ns}.organization_memberships (organization_id,account_id,scope_code) VALUES (:org,:account,'ORG_PROJECT_ADMIN')"
                ),
                {"org": ids["org_a"], "account": ids["manager"]},
            )
            connection.execute(
                text(
                    f"INSERT INTO {ns}.platform_role_grants (account_id,role_code,granted_by_account_id,reason) VALUES (:account,'PLATFORM_ADMIN',:actor,'SIM grant only')"
                ),
                {"account": ids["manager"], "actor": ids["account"]},
            )
            for suffix, role in [("a", "EXPERT"), ("b", "VIEWER")]:
                connection.execute(
                    text(
                        f"INSERT INTO {ns}.projects (id,organization_id,code,name) VALUES (:id,:org,:code,:code)"
                    ),
                    {
                        "id": ids["project_" + suffix],
                        "org": ids["org_" + suffix],
                        "code": "SIM-PROJECT-" + suffix,
                    },
                )
                connection.execute(
                    text(
                        f"INSERT INTO {ns}.project_memberships (id,project_id,account_id) VALUES (:member,:project,:account)"
                    ),
                    {
                        "member": ids["member_" + suffix],
                        "project": ids["project_" + suffix],
                        "account": ids["account"],
                    },
                )
                connection.execute(
                    text(
                        f"INSERT INTO {ns}.membership_authorization_versions (project_id,membership_id,version,account_id,status_snapshot,role_codes,changed_by_account_id,reason) VALUES (:project,:member,1,:account,'active',:roles,:actor,'SIM initial roles')"
                    ),
                    {
                        "member": ids["member_" + suffix],
                        "project": ids["project_" + suffix],
                        "account": ids["account"],
                        "roles": [role],
                        "actor": ids["manager"],
                    },
                )
        yield settings, schema, engine, ids


def roles(connection, schema, ids, suffix="a", account="account"):
    return [
        binding.role_code
        for binding in active_role_bindings(
            connection, schema=schema, project_id=ids["project_" + suffix], account_id=ids[account]
        )
    ]


def change(connection, schema, ids, **overrides):
    values = {
        "schema": schema,
        "project_id": ids["project_a"],
        "membership_id": ids["member_a"],
        "expected_version": 1,
        "status": MembershipStatus.ACTIVE,
        "role_codes": (ProjectRole.VIEWER,),
        "explicit_actions": (),
        "changed_by_account_id": ids["manager"],
        "reason": "SIM reviewed role change",
    }
    values.update(overrides)
    return persist_authorization_change(connection, **values)


def snapshot(connection, schema, ids):
    data = connection.execute(
        text(
            f'SELECT to_jsonb(v)::text FROM "{schema}".membership_authorization_versions v WHERE membership_id=:member AND version=1'
        ),
        {"member": ids["member_a"]},
    ).scalar_one()
    return hashlib.sha256(data.encode()).hexdigest()


def test_current_head_and_historical_adjacent_revision(permission_database):
    settings, schema, engine, _ids = permission_database
    with engine.connect() as connection:
        assert (
            connection.execute(
                text(f'SELECT version_num FROM "{schema}".alembic_version')
            ).scalar_one()
            == "0003"
        )
    # This schema contains only this test's synthetic fixtures and is disposable.
    migrate(
        settings, schema=schema, direction="downgrade", revision="0002", allow_test_downgrade=True
    )
    migrate(settings, schema=schema, revision="0003")
    with engine.connect() as connection:
        assert (
            connection.execute(text(f'SELECT count(*) FROM "{schema}".accounts')).scalar_one() == 0
        )


def test_same_account_roles_are_scoped_and_admin_does_not_inherit(permission_database):
    _settings, schema, engine, ids = permission_database
    with engine.connect() as connection:
        assert roles(connection, schema, ids) == [ProjectRole.EXPERT]
        assert roles(connection, schema, ids, "b") == [ProjectRole.VIEWER]
        assert roles(connection, schema, ids, account="manager") == []
        same_subject = connection.execute(
            text(
                f'SELECT count(DISTINCT actor_subject_id) FROM "{schema}".accounts WHERE id IN (:one,:two)'
            ),
            {"one": ids["account"], "two": ids["second_account"]},
        ).scalar_one()
        assert same_subject == 1


def test_member_disable_excludes_new_bindings_and_preserves_history(permission_database):
    _settings, schema, engine, ids = permission_database
    with engine.begin() as connection:
        old_hash = snapshot(connection, schema, ids)
        connection.execute(
            text(
                f'CREATE TABLE "{schema}".history_reference_probe (project_id uuid,membership_id uuid,version bigint,FOREIGN KEY(project_id,membership_id,version) REFERENCES "{schema}".membership_authorization_versions(project_id,membership_id,version) ON DELETE RESTRICT)'
            )
        )
        connection.execute(
            text(f'INSERT INTO "{schema}".history_reference_probe VALUES (:project,:member,1)'),
            {"project": ids["project_a"], "member": ids["member_a"]},
        )
        change(connection, schema, ids, status=MembershipStatus.REVOKED, role_codes=())
    with engine.connect() as connection:
        assert roles(connection, schema, ids) == []
        assert roles(connection, schema, ids, "b") == [ProjectRole.VIEWER]
        assert snapshot(connection, schema, ids) == old_hash
        assert (
            connection.execute(
                text(f'SELECT count(*) FROM "{schema}".history_reference_probe')
            ).scalar_one()
            == 1
        )
    for sql in [
        f'DELETE FROM "{schema}".accounts WHERE id=:id',
        f'DELETE FROM "{schema}".project_memberships WHERE account_id=:id',
    ]:
        with pytest.raises(IntegrityError), engine.begin() as connection:
            connection.execute(text(sql), {"id": ids["account"]})


@pytest.mark.parametrize("entity", ["account", "subject", "organization", "project"])
def test_disable_scope_filters_new_bindings_without_removing_history(permission_database, entity):
    _settings, schema, engine, ids = permission_database
    statements = {
        "account": (
            "accounts",
            "status='disabled',security_version=security_version+1",
            ids["account"],
        ),
        "subject": ("actor_subjects", "status='disabled'", ids["person"]),
        "organization": ("organizations", "status='suspended'", ids["org_a"]),
        "project": ("projects", "status='suspended'", ids["project_a"]),
    }
    table, update, identity = statements[entity]
    with engine.begin() as connection:
        old_hash = snapshot(connection, schema, ids)
        connection.execute(
            text(f'UPDATE "{schema}".{table} SET {update} WHERE id=:id'), {"id": identity}
        )
    with engine.connect() as connection:
        assert roles(connection, schema, ids) == []
        assert snapshot(connection, schema, ids) == old_hash
        if entity in {"organization", "project"}:
            assert roles(connection, schema, ids, "b") == [ProjectRole.VIEWER]


def test_cross_project_foreign_keys_and_duplicate_membership_rejected(permission_database):
    _settings, schema, engine, ids = permission_database
    with pytest.raises(IntegrityError), engine.begin() as connection:
        connection.execute(
            text(
                f"INSERT INTO \"{schema}\".membership_authorization_versions (project_id,membership_id,version,account_id,status_snapshot,role_codes,changed_by_account_id,reason) VALUES (:project,:member,2,:account,'active',ARRAY['VIEWER'],:actor,'cross-project must fail')"
            ),
            {
                "project": ids["project_b"],
                "member": ids["member_a"],
                "account": ids["account"],
                "actor": ids["manager"],
            },
        )
    with engine.begin() as connection:
        connection.execute(
            text(
                f'CREATE TABLE "{schema}".resource_scope_probe (id uuid PRIMARY KEY,project_id uuid NOT NULL,author_membership_id uuid NOT NULL,FOREIGN KEY(project_id,author_membership_id) REFERENCES "{schema}".project_memberships(project_id,id))'
            )
        )
    with pytest.raises(IntegrityError), engine.begin() as connection:
        connection.execute(
            text(f'INSERT INTO "{schema}".resource_scope_probe VALUES (:id,:project,:member)'),
            {"id": uuid4(), "project": ids["project_b"], "member": ids["member_a"]},
        )
    with pytest.raises(IntegrityError), engine.begin() as connection:
        connection.execute(
            text(
                f'INSERT INTO "{schema}".project_memberships(project_id,account_id) VALUES (:project,:account)'
            ),
            {"project": ids["project_a"], "account": ids["account"]},
        )


@pytest.mark.parametrize("invalid_roles", [["PLATFORM_ADMIN"], ["EXPERT", "EXPERT"], [None], []])
def test_invalid_role_snapshot_rolls_back_current_pointer(permission_database, invalid_roles):
    _settings, schema, engine, ids = permission_database
    with pytest.raises(IntegrityError), engine.begin() as connection:
        change(connection, schema, ids, role_codes=tuple(invalid_roles))
    with engine.connect() as connection:
        assert roles(connection, schema, ids) == [ProjectRole.EXPERT]


def test_old_snapshot_and_partial_or_skipped_version_updates_rejected(permission_database):
    _settings, schema, engine, ids = permission_database
    queries = [
        f"UPDATE \"{schema}\".membership_authorization_versions SET reason='overwrite' WHERE membership_id=:member",
        f'DELETE FROM "{schema}".membership_authorization_versions WHERE membership_id=:member',
        f'UPDATE "{schema}".project_memberships SET authorization_version=3 WHERE id=:member',
        f'UPDATE "{schema}".project_memberships SET authorization_version=2 WHERE id=:member',
        f"INSERT INTO \"{schema}\".membership_authorization_versions (project_id,membership_id,version,account_id,status_snapshot,role_codes,changed_by_account_id,reason) VALUES (:project,:member,2,:account,'active',ARRAY['VIEWER'],:actor,'unpublished snapshot')",
    ]
    for sql in queries:
        with pytest.raises(IntegrityError), engine.begin() as connection:
            connection.execute(
                text(sql),
                {
                    "member": ids["member_a"],
                    "project": ids["project_a"],
                    "account": ids["account"],
                    "actor": ids["manager"],
                },
            )
    with engine.connect() as connection:
        assert roles(connection, schema, ids) == [ProjectRole.EXPERT]


def test_two_pointer_advances_cannot_skip_predecessor_snapshot(
    permission_database, record_property
):
    _settings, schema, engine, ids = permission_database
    with engine.connect() as connection:
        old_hash = snapshot(connection, schema, ids)
    with (
        pytest.raises(IntegrityError, match="authorization_version_requires_predecessor"),
        engine.begin() as connection,
    ):
        for version in (2, 3):
            connection.execute(
                text(
                    f'UPDATE "{schema}".project_memberships SET authorization_version=:version WHERE id=:member'
                ),
                {"version": version, "member": ids["member_a"]},
            )
        connection.execute(
            text(
                f"INSERT INTO \"{schema}\".membership_authorization_versions (project_id,membership_id,version,account_id,status_snapshot,role_codes,changed_by_account_id,reason) VALUES (:project,:member,3,:account,'active',ARRAY['VIEWER'],:actor,'SIM missing v2 must fail at commit')"
            ),
            {
                "project": ids["project_a"],
                "member": ids["member_a"],
                "account": ids["account"],
                "actor": ids["manager"],
            },
        )
        # Prove the deferred check sees the attempted gap only at commit.
        assert connection.execute(
            text(
                f'SELECT array_agg(version ORDER BY version) FROM "{schema}".membership_authorization_versions WHERE membership_id=:member'
            ),
            {"member": ids["member_a"]},
        ).scalar_one() == [1, 3]
    with engine.connect() as connection:
        assert (
            connection.execute(
                text(
                    f'SELECT authorization_version FROM "{schema}".project_memberships WHERE id=:member'
                ),
                {"member": ids["member_a"]},
            ).scalar_one()
            == 1
        )
        assert connection.execute(
            text(
                f'SELECT array_agg(version ORDER BY version) FROM "{schema}".membership_authorization_versions WHERE membership_id=:member'
            ),
            {"member": ids["member_a"]},
        ).scalar_one() == [1]
        assert snapshot(connection, schema, ids) == old_hash
    record_property(
        "missing_predecessor_result",
        json.dumps(
            {
                "attempted_versions": [1, 3],
                "outcome": "rejected_at_commit",
                "sqlstate": "23514",
                "persisted_versions": [1],
                "current": 1,
            }
        ),
    )


def test_complete_chain_can_publish_in_one_transaction(permission_database, record_property):
    _settings, schema, engine, ids = permission_database
    with engine.begin() as connection:
        old_hash = snapshot(connection, schema, ids)
        for version in (2, 3):
            connection.execute(
                text(
                    f'UPDATE "{schema}".project_memberships SET authorization_version=:version WHERE id=:member'
                ),
                {"version": version, "member": ids["member_a"]},
            )
        # Insert out of order deliberately: deferred validation must allow a
        # complete chain in the same transaction, not depend on statement order.
        for version in (3, 2):
            connection.execute(
                text(
                    f"INSERT INTO \"{schema}\".membership_authorization_versions (project_id,membership_id,version,account_id,status_snapshot,role_codes,changed_by_account_id,reason) VALUES (:project,:member,:version,:account,'active',ARRAY['VIEWER'],:actor,'SIM complete chain in one transaction')"
                ),
                {
                    "project": ids["project_a"],
                    "member": ids["member_a"],
                    "version": version,
                    "account": ids["account"],
                    "actor": ids["manager"],
                },
            )
    with engine.connect() as connection:
        assert connection.execute(
            text(
                f'SELECT array_agg(version ORDER BY version) FROM "{schema}".membership_authorization_versions WHERE membership_id=:member'
            ),
            {"member": ids["member_a"]},
        ).scalar_one() == [1, 2, 3]
        assert (
            connection.execute(
                text(
                    f'SELECT authorization_version FROM "{schema}".project_memberships WHERE id=:member'
                ),
                {"member": ids["member_a"]},
            ).scalar_one()
            == 3
        )
        assert roles(connection, schema, ids) == [ProjectRole.VIEWER]
        assert snapshot(connection, schema, ids) == old_hash
    record_property(
        "complete_predecessor_chain_result",
        json.dumps(
            {
                "insert_order": [3, 2],
                "outcome": "committed",
                "persisted_versions": [1, 2, 3],
                "current": 3,
            }
        ),
    )


def test_verified_identity_requires_reference_and_service_cannot_be_verified(permission_database):
    _settings, schema, engine, ids = permission_database
    for identity, reference in [
        (ids["person"], None),
        (ids["service"], "SIM-not-real-appointment"),
    ]:
        with pytest.raises(IntegrityError), engine.begin() as connection:
            connection.execute(
                text(
                    f"UPDATE \"{schema}\".actor_subjects SET identity_state='verified',identity_reference=:reference WHERE id=:id"
                ),
                {"id": identity, "reference": reference},
            )


def test_trigger_reads_its_own_schema_even_with_temporary_namesake(permission_database):
    _settings, schema, engine, ids = permission_database
    with engine.begin() as connection:
        connection.exec_driver_sql(
            "CREATE TEMP TABLE project_memberships (project_id uuid,id uuid,"
            "authorization_version bigint) ON COMMIT DROP"
        )
        connection.execute(
            text("INSERT INTO project_memberships VALUES (:project,:member,0)"),
            {"project": ids["project_a"], "member": ids["member_a"]},
        )
        assert (
            connection.exec_driver_sql(
                "SELECT authorization_version FROM project_memberships"
            ).scalar_one()
            == 0
        )
        change(connection, schema, ids)
    with engine.connect() as connection:
        assert roles(connection, schema, ids) == [ProjectRole.VIEWER]
        binding = active_role_bindings(
            connection, schema=schema, project_id=ids["project_a"], account_id=ids["account"]
        )[0]
        assert binding.explicit_actions == ()
        assert binding.policy_version == "T005-v1"
    with pytest.raises(IntegrityError), engine.begin() as connection:
        connection.execute(
            text(
                f'UPDATE "{schema}".project_memberships SET authorization_version=1 WHERE id=:member'
            ),
            {"member": ids["member_a"]},
        )


def test_platform_revocation_retains_original_grant_and_cannot_rewrite_actor(permission_database):
    _settings, schema, engine, ids = permission_database
    with pytest.raises(IntegrityError), engine.begin() as connection:
        connection.execute(
            text(f'UPDATE "{schema}".platform_role_grants SET account_id=:id'),
            {"id": ids["account"]},
        )
    with engine.begin() as connection:
        connection.execute(
            text(f'UPDATE "{schema}".platform_role_grants SET revoked_at=CURRENT_TIMESTAMP')
        )
    with pytest.raises(IntegrityError), engine.begin() as connection:
        connection.execute(text(f'UPDATE "{schema}".platform_role_grants SET revoked_at=NULL'))
    with engine.connect() as connection:
        assert (
            connection.execute(
                text(
                    f'SELECT count(*) FROM "{schema}".platform_role_grants WHERE revoked_at IS NOT NULL'
                )
            ).scalar_one()
            == 1
        )


def test_two_real_transactions_compete_for_same_authorization_version(
    permission_database, record_property
):
    _settings, schema, engine, ids = permission_database
    barrier = Barrier(2)

    def contender(role):
        pid = None
        observed = None
        try:
            with engine.begin() as connection:
                connection.exec_driver_sql("SET LOCAL lock_timeout='5s'")
                connection.exec_driver_sql("SET LOCAL statement_timeout='8s'")
                pid = connection.exec_driver_sql("SELECT pg_backend_pid()").scalar_one()
                observed = connection.execute(
                    text(
                        f'SELECT authorization_version FROM "{schema}".project_memberships WHERE id=:member'
                    ),
                    {"member": ids["member_a"]},
                ).scalar_one()
                barrier.wait(timeout=10)
                change(connection, schema, ids, expected_version=observed, role_codes=(role,))
            return {"pid": pid, "observed": observed, "outcome": "committed", "role": str(role)}
        except AuthorizationVersionConflict:
            return {"pid": pid, "observed": observed, "outcome": "conflict", "role": str(role)}

    with engine.connect() as connection:
        old_hash = snapshot(connection, schema, ids)
    with ThreadPoolExecutor(max_workers=2) as executor:
        futures = [
            executor.submit(contender, role) for role in (ProjectRole.VIEWER, ProjectRole.INSPECTOR)
        ]
        results = [future.result(timeout=15) for future in futures]
    assert len({result["pid"] for result in results}) == 2
    assert [result["observed"] for result in results] == [1, 1]
    assert sorted(result["outcome"] for result in results) == ["committed", "conflict"]
    record_property("actual_two_transaction_results", json.dumps(results))
    print("CONCURRENT_POSTGRES_RESULTS=" + json.dumps(results))
    with engine.connect() as connection:
        versions = (
            connection.execute(
                text(
                    f'SELECT version FROM "{schema}".membership_authorization_versions WHERE membership_id=:member ORDER BY version'
                ),
                {"member": ids["member_a"]},
            )
            .scalars()
            .all()
        )
        assert versions == [1, 2]
        assert snapshot(connection, schema, ids) == old_hash
