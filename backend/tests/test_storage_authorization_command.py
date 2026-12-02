"""Real PG T036 seam tests; SIM task/intent readers exist only in this file.

These tables are test probes, not T040 persistent schema or a T047 task adapter.
No upload byte IO, business audit, HTTP replay, or production policy is implied.
"""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, replace
from threading import Event
from uuid import uuid4

import pytest
from sqlalchemy import text
from test_authentication import auth_db as auth_db  # noqa: PLC0414
from test_authentication import client_for, login
from test_authorization import ProbeAdapter, grant
from test_authorization import permissions_db as permissions_db  # noqa: PLC0414

from citong.modules.authorization.models import CommandLookup, ResourceRef
from citong.modules.authorization.policy import deny
from citong.modules.authorization.service import Authorization
from citong.modules.identity.authentication import AuthError

pytestmark = pytest.mark.database


@dataclass(frozen=True)
class RequestProbe:
    expected_version: int = 1
    body_matches: bool = True


class PolicyProbe:
    action = "capture.execute"

    def __init__(self, db):
        self.db = db
        self.visibility_checks = 0
        self.lookup_attempt = None
        self.visibility_attempt = None
        self.bad_scope = False

    def lock_scope_and_lookup(self, connection, scope, request):
        if self.lookup_attempt:
            self.lookup_attempt.set()
        row = (
            connection.execute(
                text(f"SELECT * FROM {self.db['ns']}.t040_intent_probe WHERE id=:id FOR UPDATE"),
                {"id": scope.target.id},
            )
            .mappings()
            .one()
        )
        # The real registered policy must validate its immutable ownership relations.
        if row["project_id"] != scope.project_id or row["actor_id"] != scope.actor_subject_id:
            deny("RESOURCE_UNAVAILABLE", 404)
        if self.bad_scope:
            scope = replace(scope, account_id=uuid4())
        return CommandLookup(
            scope, (ResourceRef("probe", row["task_id"]),), row["operation_id"], row["state"]
        )

    def check_result_visibility(self, connection, lookup, decisions):
        self.visibility_checks += 1
        if self.visibility_attempt:
            self.visibility_attempt.set()
        project = connection.execute(
            text(f"SELECT project_id FROM {self.db['ns']}.t040_result_probe FOR UPDATE")
        ).scalar_one()
        if project != lookup.scope.project_id:
            deny("RESOURCE_UNAVAILABLE", 404)


@pytest.fixture
def command_db(permissions_db):
    db = permissions_db
    db["intent_id"] = uuid4()
    with db["engine"].begin() as c:
        c.execute(
            text(
                f"CREATE TABLE {db['ns']}.t040_intent_probe "
                "(id uuid PRIMARY KEY,project_id uuid,actor_id uuid,task_id uuid,"
                "version bigint NOT NULL,state text NOT NULL,operation_id uuid)"
            )
        )
        c.execute(text(f"CREATE TABLE {db['ns']}.t040_result_probe (project_id uuid)"))
        c.execute(
            text(f"INSERT INTO {db['ns']}.t040_result_probe VALUES (:project)"),
            {"project": db["project_a"]},
        )
        c.execute(
            text(
                f"INSERT INTO {db['ns']}.t040_intent_probe VALUES "
                "(:id,:project,:actor,:task,1,'new',NULL)"
            ),
            {
                "id": db["intent_id"],
                "project": db["project_a"],
                "actor": db["ids"]["user_subject"],
                "task": db["resource_a"],
            },
        )
    return db


def build(client, db, policy):
    return Authorization(
        client.app.state.authentication,
        adapters={"probe": ProbeAdapter(db["ns"])},
        command_policies={"sim.upload": policy},
    )


def invoke(service, token, db, request=RequestProbe(), policy="sim.upload"):
    return service.command(
        token, db["project_a"], policy, ResourceRef("upload_intent", db["intent_id"]), request
    )


def complete(c, authorized, db, request):
    # The operation/body response and intent CAS happen ONLY after current auth.
    if not request.body_matches:
        deny("RESOURCE_VERSION_CONFLICT", 409)
    if authorized.lookup.state == "succeeded":
        return authorized.lookup.operation_id
    if authorized.lookup.state != "new":
        deny("RESOURCE_VERSION_CONFLICT", 409)
    operation = uuid4()
    changed = c.execute(
        text(
            f"UPDATE {db['ns']}.t040_intent_probe "
            "SET version=version+1,state='succeeded',operation_id=:op "
            "WHERE id=:id AND version=:version"
        ),
        {"op": operation, "id": db["intent_id"], "version": request.expected_version},
    ).rowcount
    if changed != 1:
        deny("RESOURCE_VERSION_CONFLICT", 409)
    return operation


def set_state(db, state):
    with db["engine"].begin() as c:
        c.execute(
            text(f"UPDATE {db['ns']}.t040_intent_probe SET state=:state,operation_id=:op"),
            {"state": state, "op": None if state == "new" else uuid4()},
        )


def test_old_intent_version_replays_only_while_task_currently_authorized(command_db):
    db = command_db
    policy = PolicyProbe(db)
    with client_for(db) as client:
        login(client, db)
        token = client.cookies.get("citong_dev_session")
        service = build(client, db, policy)
        request = RequestProbe(expected_version=1)
        with invoke(service, token, db, request) as (c, decision):
            original = complete(c, decision, db, request)
        with invoke(service, token, db, request) as (c, decision):
            assert decision.lookup.state == "succeeded"
            assert complete(c, decision, db, request) == original
        with db["engine"].connect() as c:
            assert (
                c.execute(text(f"SELECT version FROM {db['ns']}.t040_intent_probe")).scalar_one()
                == 2
            )
        assert policy.visibility_checks == 1


@pytest.mark.parametrize("state", ["new", "in_progress", "succeeded", "rejected", "expired"])
@pytest.mark.parametrize("body_matches", [True, False])
def test_task_withdrawal_precedes_every_key_state_and_body_conflict(
    command_db, state, body_matches
):
    db = command_db
    set_state(db, state)
    with db["engine"].begin() as c:
        c.execute(
            text(f"UPDATE {db['ns']}.authz_probe SET allowed_actions=ARRAY[]::text[] WHERE id=:id"),
            {"id": db["resource_a"]},
        )
    policy = PolicyProbe(db)
    with client_for(db) as client:
        login(client, db)
        service = build(client, db, policy)
        with (
            pytest.raises(AuthError) as raised,
            invoke(
                service,
                client.cookies.get("citong_dev_session"),
                db,
                RequestProbe(body_matches=body_matches),
            ),
        ):
            pytest.fail("key-specific branch must be unreachable")
        assert (raised.value.code, raised.value.status) == ("AUTH_FORBIDDEN", 403)
        assert policy.visibility_checks == 0
        assert "operation" not in str(raised.value).lower()


@pytest.mark.parametrize("missing", ["assignment", "access_scope", "data_use"])
def test_current_required_permission_is_not_skipped_for_replay(command_db, missing):
    db = command_db
    set_state(db, "succeeded")
    with db["engine"].begin() as c:
        c.execute(
            text(
                f"UPDATE {db['ns']}.resource_authorizations SET revoked_at=clock_timestamp() WHERE kind=:kind"
            ),
            {"kind": missing},
        )
    with client_for(db) as client:
        login(client, db)
        with (
            pytest.raises(AuthError) as raised,
            invoke(
                build(client, db, PolicyProbe(db)), client.cookies.get("citong_dev_session"), db
            ),
        ):
            pytest.fail("revoked input must deny before replay")
        assert raised.value.code == "AUTH_FORBIDDEN"


def test_result_scope_and_server_scope_fail_closed(command_db):
    db = command_db
    set_state(db, "succeeded")
    with db["engine"].begin() as c:
        c.execute(
            text(f"UPDATE {db['ns']}.t040_result_probe SET project_id=:other"),
            {"other": db["project_b"]},
        )
    policy = PolicyProbe(db)
    with client_for(db) as client:
        login(client, db)
        service = build(client, db, policy)
        token = client.cookies.get("citong_dev_session")
        with pytest.raises(AuthError) as raised, invoke(service, token, db):
            pytest.fail("result scope moved")
        assert raised.value.code == "RESOURCE_UNAVAILABLE"
        policy.bad_scope = True
        with pytest.raises(AuthError) as raised, invoke(service, token, db):
            pytest.fail("policy changed current identity scope")
        assert raised.value.code == "AUTHORIZATION_CONTEXT_UNAVAILABLE"


@pytest.mark.parametrize("mode", ["unregistered", "professional"])
def test_no_default_or_professional_replay_policy(command_db, mode):
    db = command_db
    policy = PolicyProbe(db)
    if mode == "professional":
        policy.action = "review.approve"
    with client_for(db) as client:
        login(client, db)
        with (
            pytest.raises(AuthError) as raised,
            invoke(
                build(client, db, policy),
                client.cookies.get("citong_dev_session"),
                db,
                policy="absent" if mode == "unregistered" else "sim.upload",
            ),
        ):
            pytest.fail("unregistered policy")
        assert raised.value.code == "AUTHORIZATION_ACTION_UNAVAILABLE"


@pytest.mark.parametrize("boundary", ["lookup", "visibility"])
def test_expiry_rechecked_after_each_lock_boundary(command_db, boundary):
    db = command_db
    set_state(db, "succeeded")
    with db["engine"].begin() as c:
        c.execute(
            text(
                f"UPDATE {db['ns']}.resource_authorizations "
                "SET revoked_at=clock_timestamp() "
                "WHERE kind='assignment' AND account_id=:actor"
            ),
            {"actor": db["ids"]["user"]},
        )
        identity = grant(c, db, "assignment", valid_seconds=2)
        deadline = c.execute(
            text(f"SELECT valid_until FROM {db['ns']}.resource_authorizations WHERE id=:id"),
            {"id": identity},
        ).scalar_one()
    policy = PolicyProbe(db)
    event = Event()
    setattr(policy, boundary + "_attempt", event)
    table = "t040_intent_probe" if boundary == "lookup" else "t040_result_probe"
    with client_for(db) as client:
        login(client, db)
        service = build(client, db, policy)
        token = client.cookies.get("citong_dev_session")

        def run():
            with pytest.raises(AuthError) as raised, invoke(service, token, db):
                pytest.fail("permission expired while waiting")
            return raised.value.code

        with ThreadPoolExecutor(max_workers=1) as pool:
            with db["engine"].begin() as locker:
                locker.execute(text(f"SELECT * FROM {db['ns']}.{table} FOR UPDATE"))
                future = pool.submit(run)
                assert event.wait(1.5)
                locker.execute(
                    text(
                        "SELECT pg_sleep(GREATEST(EXTRACT(EPOCH FROM "
                        "(CAST(:deadline AS timestamptz)-clock_timestamp())),0)+0.03)"
                    ),
                    {"deadline": deadline},
                )
            assert future.result(timeout=5) == "AUTH_FORBIDDEN"


def test_failed_caller_transaction_rolls_back_allow_and_intent(command_db):
    db = command_db
    with client_for(db) as client:
        login(client, db)
        service = build(client, db, PolicyProbe(db))
        with (
            pytest.raises(AuthError),
            invoke(service, client.cookies.get("citong_dev_session"), db) as (c, decision),
        ):
            complete(c, decision, db, RequestProbe())
            deny("AUTHORIZATION_CONTEXT_UNAVAILABLE", 503)
    with db["engine"].connect() as c:
        assert (
            c.execute(text(f"SELECT version FROM {db['ns']}.t040_intent_probe")).scalar_one() == 1
        )
        rows = (
            c.execute(
                text(
                    f"SELECT outcome FROM {db['ns']}.authorization_events WHERE action='capture.execute'"
                )
            )
            .scalars()
            .all()
        )
        assert rows == ["deny"]
