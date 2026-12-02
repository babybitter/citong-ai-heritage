"""Actual PostgreSQL audit atomicity, current-authority reads, and immutable history."""

import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from uuid import uuid4

import pytest
from pydantic import ValidationError
from sqlalchemy import text
from sqlalchemy.exc import DataError, IntegrityError
from test_authentication import auth_db as auth_db  # noqa: PLC0414
from test_authentication import client_for, login
from test_authorization import grant
from test_authorization import permissions_db as permissions_db  # noqa: PLC0414

from citong.migrations import migrate
from citong.modules.audit.models import AuthorizationReferences, BusinessEvent, ChangeSummary
from citong.modules.audit.repository import AuditReader, append_business_event
from citong.modules.identity.models import ExplicitAction, MembershipStatus, ProjectRole
from citong.modules.identity.repository import persist_authorization_change
from citong.modules.seeding.catalog import identity
from citong.modules.seeding.repository import seed


def set_role(c, db, name, roles, *, audit=True):
    member = db["members"][name, "project_a"]
    version = c.execute(
        text(f"SELECT authorization_version FROM {db['ns']}.project_memberships WHERE id=:id"),
        {"id": member},
    ).scalar_one()
    persist_authorization_change(
        c,
        schema=db["schema"],
        project_id=db["project_a"],
        membership_id=member,
        expected_version=version,
        status=MembershipStatus.ACTIVE,
        role_codes=tuple(ProjectRole(r) for r in roles),
        explicit_actions=(ExplicitAction.AUDIT_READ,) if audit else (),
        changed_by_account_id=db["ids"]["admin"],
        reason="SIM audit scope",
    )


@pytest.fixture
def audit_db(permissions_db):
    db = permissions_db
    migrate(db["settings"], schema=db["schema"], revision="0010")
    db["audit_grants"] = {}
    with db["engine"].begin() as c:
        for name, role in (("user", "EXPERT"), ("clone", "EXPERT"), ("admin", "PROJECT_MANAGER")):
            set_role(c, db, name, [role])
            db["audit_grants"][name] = grant(c, db, "access_scope", name, actions=["audit.read"])
    return db


def event(db, name="user", **changes):
    values = {
        "event_type": "upload.confirmed",
        "request_id": uuid4(),
        "correlation_id": uuid4(),
        "project_id": db["project_a"],
        "actor_subject_id": db["ids"][name + "_subject"],
        "actor_account_id": db["ids"][name],
        "actor_kind": "person",
        "action": "capture.execute",
        "object_kind": "upload",
        "object_id": uuid4(),
        "operation_id": uuid4(),
        "before_version": "1",
        "after_version": "2",
        "expected_version": "1",
        "outcome": "committed",
        "reason_code": "CONFIRMED",
        "change_summary": ChangeSummary(
            changed_fields=("state", "version"),
            from_state="staged",
            to_state="confirmed",
            evidence_count=1,
        ),
        "authorization_context_refs": AuthorizationReferences(
            membership_id=db["members"][name, "project_a"],
            authorization_version="2",
            policy_version="T005-v1",
            input_record_ids=(db["audit_grants"][name],),
        ),
    }
    values.update(changes)
    return BusinessEvent(**values)


def append(db, value):
    with db["engine"].begin() as c:
        return append_business_event(c, value, schema=db["schema"])


def count(db):
    with db["engine"].connect() as c:
        return c.execute(
            text(f"SELECT count(*) FROM {db['ns']}.business_audit_events")
        ).scalar_one()


def test_same_transaction_rollback_and_failed_audit_rolls_back_business(audit_db):
    db = audit_db
    with pytest.raises(RuntimeError), db["engine"].begin() as c:
        c.execute(
            text(f"UPDATE {db['ns']}.authz_probe SET writes=writes+1 WHERE id=:id"),
            {"id": db["resource_a"]},
        )
        append_business_event(c, event(db), schema=db["schema"])
        raise RuntimeError("SIM operation failure")
    assert count(db) == 0
    original = event(db)
    append(db, original)
    with pytest.raises(IntegrityError), db["engine"].begin() as c:
        c.execute(
            text(f"UPDATE {db['ns']}.authz_probe SET writes=writes+1 WHERE id=:id"),
            {"id": db["resource_a"]},
        )
        append_business_event(c, original, schema=db["schema"])
    with db["engine"].connect() as c:
        assert (
            c.execute(
                text(f"SELECT writes FROM {db['ns']}.authz_probe WHERE id=:id"),
                {"id": db["resource_a"]},
            ).scalar_one()
            == 0
        )
    assert count(db) == 1


@pytest.mark.parametrize(
    "command", ["UPDATE {table} SET outcome='denied'", "DELETE FROM {table}", "TRUNCATE {table}"]
)
def test_audit_update_delete_truncate_rejected(audit_db, command):
    db = audit_db
    append(db, event(db))
    with pytest.raises(IntegrityError), db["engine"].begin() as c:
        c.execute(text(command.format(table=f"{db['ns']}.business_audit_events")))
    assert count(db) == 1


def test_replay_references_original_without_second_success(audit_db):
    db = audit_db
    first = append(db, event(db))
    replay = BusinessEvent.model_validate_json(first.event.model_dump_json()).model_copy(
        update={
            "event_type": "idempotency.replayed",
            "outcome": "replayed",
            "reason_code": "REPLAYED",
            "request_id": uuid4(),
            "causation_event_id": first.event_id,
            "change_summary": ChangeSummary(),
        }
    )
    second = append(db, replay)
    assert second.event_id != first.event_id and count(db) == 2
    with pytest.raises(IntegrityError):
        append(db, replay.model_copy(update={"operation_id": uuid4()}))
    assert count(db) == 2


def test_database_rejects_fake_actor_membership_and_payload_projection(audit_db):
    db = audit_db
    for changes in (
        {"actor_subject_id": db["ids"]["admin_subject"]},
        {"project_id": db["project_b"]},
        {
            "authorization_context_refs": AuthorizationReferences(
                membership_id=db["members"]["admin", "project_a"],
                authorization_version="2",
                policy_version="T005-v1",
            )
        },
    ):
        with pytest.raises((IntegrityError, ValueError)):
            append(db, event(db, **changes))
    value = event(db)
    payload = value.model_dump(mode="json")
    payload["password"] = "SENSITIVE_SENTINEL"
    columns = (
        "project_id",
        "actor_subject_id",
        "actor_account_id",
        "event_type",
        "request_id",
        "correlation_id",
        "operation_id",
        "object_id",
        "outcome",
    )
    values = {name: getattr(value, name) for name in columns}
    values["payload"] = json.dumps(payload)
    with pytest.raises(IntegrityError), db["engine"].begin() as c:
        c.execute(
            text(
                f"INSERT INTO {db['ns']}.business_audit_events({','.join(columns)},payload) VALUES({','.join(':' + n for n in columns)},CAST(:payload AS jsonb))"
            ),
            values,
        )
    assert count(db) == 0


@pytest.mark.parametrize(
    "key,value",
    [
        ("authorization_context_refs.authorization_version", 2),
        ("authorization_context_refs.authorization_version", "02"),
        ("authorization_context_refs.authorization_version", None),
        ("authorization_context_refs.membership_id", True),
        ("authorization_context_refs.input_record_ids", [12345678901234567890123456789012]),
        ("idempotency_key_id", 123),
        ("idempotency_key_id", True),
        ("change_summary.evidence_count", 1.0),
        ("change_summary.changed_fields", ["password"]),
        ("reason_code", None),
        ("reason_code", "SIM_SECRET_free_text"),
    ],
)
def test_raw_sql_cannot_persist_records_that_break_strict_audit_reader(audit_db, key, value):
    db = audit_db
    original = event(db, idempotency_key_digest="a" * 64, idempotency_key_id="test-key")
    payload = original.model_dump(mode="json")
    parts = key.split(".")
    target = payload if len(parts) == 1 else payload[parts[0]]
    target[parts[-1]] = value
    columns = (
        "project_id",
        "actor_subject_id",
        "actor_account_id",
        "event_type",
        "request_id",
        "correlation_id",
        "operation_id",
        "run_id",
        "attempt_id",
        "causation_event_id",
        "object_id",
        "outcome",
    )
    params = {name: getattr(original, name) for name in columns}
    params["payload"] = json.dumps(payload)
    with pytest.raises((IntegrityError, DataError)), db["engine"].begin() as c:
        c.execute(
            text(
                f"INSERT INTO {db['ns']}.business_audit_events({','.join(columns)},payload) VALUES({','.join(':' + n for n in columns)},CAST(:payload AS jsonb))"
            ),
            params,
        )
    assert count(db) == 0


def test_expert_own_stable_subject_scope_precedes_pagination_and_manager_sees_project(audit_db):
    db = audit_db
    own = [append(db, event(db, "user")) for _ in range(3)]
    other = [append(db, event(db, "admin")) for _ in range(4)]
    path = f"/api/projects/{db['project_a']}/audit-events"
    for account in ("user", "clone", "admin"):
        with client_for(db) as client:
            login(client, db, account)
            cursor = None
            seen = []
            for _ in range(8):
                response = client.get(
                    path, params={"limit": 1, **({"cursor": cursor} if cursor else {})}
                )
                assert response.status_code == 200, response.text
                page = response.json()
                assert "total" not in page and len(page["items"]) == 1
                seen.extend(item["event_id"] for item in page["items"])
                cursor = page["next_cursor"]
                if cursor is None:
                    break
            expected = own + other if account == "admin" else own
            assert set(seen) == {str(item.event_id) for item in expected}


def test_cross_project_and_changed_roles_revoke_even_existing_cursor(audit_db):
    db = audit_db
    for _ in range(3):
        append(db, event(db))
    path = f"/api/projects/{db['project_a']}/audit-events"
    with client_for(db) as client:
        login(client, db)
        response = client.get(path, params={"limit": 1})
        assert response.status_code == 200
        cursor = response.json()["next_cursor"]
        assert (
            client.get(
                f"/api/projects/{db['project_b']}/audit-events", params={"cursor": cursor}
            ).status_code
            == 403
        )
        with db["engine"].begin() as c:
            set_role(c, db, "user", ["VIEWER"])
        assert client.get(path, params={"cursor": "NOT_A_CURSOR"}).status_code == 403
        assert client.get(path, params={"cursor": cursor}).status_code == 403


@pytest.mark.parametrize("role", ["INSPECTOR", "KNOWLEDGE_MANAGER", "VIEWER"])
def test_explicit_audit_action_never_enables_other_roles(audit_db, role):
    db = audit_db
    with db["engine"].begin() as c:
        set_role(c, db, "user", [role])
    with client_for(db) as client:
        login(client, db)
        assert client.get(f"/api/projects/{db['project_a']}/audit-events").status_code == 403


def test_missing_explicit_action_and_revoked_scope_deny(audit_db):
    db = audit_db
    with client_for(db) as client:
        login(client, db)
        path = f"/api/projects/{db['project_a']}/audit-events"
        with db["engine"].begin() as c:
            set_role(c, db, "user", ["EXPERT"], audit=False)
        assert client.get(path).status_code == 403
        with db["engine"].begin() as c:
            set_role(c, db, "user", ["EXPERT"])
            c.execute(
                text(
                    f"UPDATE {db['ns']}.resource_authorizations SET revoked_at=clock_timestamp() WHERE id=:id"
                ),
                {"id": db["audit_grants"]["user"]},
            )
        assert client.get(path).status_code == 403


def test_platform_admin_sees_only_unresolved_security_no_project_bypass(audit_db):
    db = audit_db
    append(db, event(db))
    security = BusinessEvent(
        event_type="platform.security.denied",
        request_id=uuid4(),
        correlation_id=uuid4(),
        actor_kind="unresolved",
        action="unregistered",
        outcome="denied",
        reason_code="AUTH_FORBIDDEN",
    )
    stored = append(db, security)
    with client_for(db) as client:
        login(client, db, "other")
        result = client.get("/api/platform/security-audit-events")
        assert result.status_code == 200, result.text
        assert [item["event_id"] for item in result.json()["items"]] == [str(stored.event_id)]
        assert client.get(f"/api/projects/{db['project_a']}/audit-events").status_code == 404
    with client_for(db) as client:
        login(client, db, "user")
        assert client.get("/api/platform/security-audit-events").status_code == 403


def test_cursor_is_bound_to_account_filters_and_current_scope(audit_db):
    db = audit_db
    for _ in range(3):
        append(db, event(db))
    path = f"/api/projects/{db['project_a']}/audit-events"
    with client_for(db) as client:
        login(client, db)
        cursor = client.get(path, params={"limit": 1}).json()["next_cursor"]
        assert (
            client.get(path, params={"cursor": cursor, "run_id": str(uuid4())}).status_code == 422
        )
        assert client.get(path + "?limit=01").status_code == 422
        assert client.get(path + "?limit=1&limit=2").status_code == 422
        assert client.get(path + "?actor_subject_id=" + str(uuid4())).status_code == 422
        login(client, db, "clone")
        assert client.get(path, params={"cursor": cursor}).status_code == 422


def test_exact_filter_and_lossless_versions(audit_db):
    db = audit_db
    original = append(
        db, event(db, before_version="9007199254740993", after_version="9223372036854775807")
    )
    append(db, event(db))
    with client_for(db) as client:
        login(client, db)
        response = client.get(
            f"/api/projects/{db['project_a']}/audit-events",
            params={"operation_id": str(original.event.operation_id)},
        )
        assert response.status_code == 200, response.text
        assert len(response.json()["items"]) == 1
        assert response.json()["items"][0]["after_version"] == "9223372036854775807"


def test_real_0010_seed_initial_and_replay_without_duplicate_rows(audit_db):
    db = audit_db
    args = {
        "repo_root": Path(__file__).resolve().parents[2],
        "schema": db["schema"],
        "target_project_id": identity("project"),
        "apply": True,
    }
    first = seed(db["settings"], **args)
    replay = seed(db["settings"], **args)
    assert first["status"] == "applied" and replay["status"] == "already_applied"
    assert first["objects"] == replay["objects"]
    assert count(db) == 0


def test_two_concurrent_commits_have_exactly_one_business_success(audit_db):
    db = audit_db
    value = event(db)

    def write():
        try:
            append(db, value)
            return "committed"
        except IntegrityError:
            return "duplicate_rejected"

    with ThreadPoolExecutor(max_workers=2) as executor:
        results = list(executor.map(lambda _: write(), range(2)))
    assert sorted(results) == ["committed", "duplicate_rejected"] and count(db) == 1


def test_cleanup_rounds_have_distinct_operation_and_exact_claim_completion(audit_db):
    db = audit_db
    upload = uuid4()
    for before in ("1", "3"):
        operation = uuid4()
        claim = append(
            db,
            event(
                db,
                event_type="storage.cleanup.claimed",
                reason_code="CLEANUP_CLAIMED",
                object_id=upload,
                operation_id=operation,
                before_version=before,
                after_version=str(int(before) + 1),
            ),
        )
        done = event(
            db,
            event_type="storage.cleanup.completed",
            reason_code="CLEANUP_COMPLETED",
            object_id=upload,
            operation_id=operation,
            before_version=str(int(before) + 1),
            after_version=str(int(before) + 2),
            causation_event_id=claim.event_id,
        )
        append(db, done)
        with pytest.raises(IntegrityError):
            append(db, done)
    assert count(db) == 4


@pytest.mark.parametrize("boundary", ["grant", "session"])
def test_scope_expiration_during_actual_sql_read_denies_before_http_delivery(
    audit_db, monkeypatch, boundary
):
    db = audit_db
    original = AuditReader._page

    def slow_page(self, connection, *args, **kwargs):
        result = original(self, connection, *args, **kwargs)
        connection.execute(text("SELECT pg_sleep(1.2)"))
        return result

    monkeypatch.setattr(AuditReader, "_page", slow_page)
    with client_for(db) as client:
        login(client, db)
        with db["engine"].begin() as c:
            if boundary == "grant":
                c.execute(
                    text(
                        f"UPDATE {db['ns']}.resource_authorizations SET revoked_at=clock_timestamp() WHERE id=:id"
                    ),
                    {"id": db["audit_grants"]["user"]},
                )
                grant(c, db, "access_scope", actions=["audit.read"], valid_seconds=1)
            else:
                c.execute(
                    text(
                        f"UPDATE {db['ns']}.auth_sessions SET absolute_expires_at=clock_timestamp()+interval '1 second',idle_expires_at=clock_timestamp()+interval '1 second' WHERE account_id=:account AND revoked_at IS NULL"
                    ),
                    {"account": db["ids"]["user"]},
                )
        result = client.get(f"/api/projects/{db['project_a']}/audit-events")
        assert result.status_code == (403 if boundary == "grant" else 401), result.text
        assert "items" not in result.json()


def test_service_event_retains_human_initiator_and_actual_service_identity(audit_db):
    db = audit_db
    value = event(
        db,
        actor_kind="service",
        initiator_account_id=db["ids"]["user"],
        service_account_id=db["ids"]["worker"],
        run_id=uuid4(),
        attempt_id=uuid4(),
    )
    append(db, value)
    with pytest.raises(IntegrityError):
        append(
            db,
            value.model_copy(
                update={"operation_id": uuid4(), "service_account_id": db["ids"]["admin"]}
            ),
        )
    assert count(db) == 1


def test_empty_audit_migration_downgrade_and_upgrade_keeps_earlier_records(auth_db):
    db = auth_db
    migrate(db["settings"], schema=db["schema"], revision="0010")
    migrate(
        db["settings"],
        schema=db["schema"],
        revision="0009",
        direction="downgrade",
        allow_test_downgrade=True,
    )
    migrate(db["settings"], schema=db["schema"], revision="0010")
    with db["engine"].connect() as c:
        assert c.execute(text(f"SELECT count(*) FROM {db['ns']}.accounts")).scalar_one() == 3


@pytest.mark.parametrize(
    "changes",
    [
        {"actor_kind": "unresolved"},
        {"actor_account_id": None},
        {"after_version": 1},
        {"outcome": "replayed"},
        {"reason_code": "password=secret"},
        {"password": "secret"},
        {
            "change_summary": {
                "changed_fields": ["password"],
                "from_state": "body text",
                "to_state": None,
                "evidence_count": 0,
            }
        },
        {"idempotency_key_digest": "a" * 64},
        {"request_fingerprint": "b" * 64},
    ],
)
def test_invalid_business_payload_rejected_without_log_values(changes):
    values = {
        "event_type": "upload.confirmed",
        "request_id": uuid4(),
        "correlation_id": uuid4(),
        "project_id": uuid4(),
        "actor_subject_id": uuid4(),
        "actor_account_id": uuid4(),
        "actor_kind": "person",
        "action": "capture.execute",
        "object_kind": "upload",
        "object_id": uuid4(),
        "operation_id": uuid4(),
        "after_version": "1",
        "outcome": "committed",
        "reason_code": "CONFIRMED",
        "authorization_context_refs": AuthorizationReferences(
            membership_id=uuid4(), authorization_version="1", policy_version="T005-v1"
        ),
    }
    values.update(changes)
    with pytest.raises(ValidationError):
        BusinessEvent(**values)
