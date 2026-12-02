"""Real PostgreSQL lock waits and a real HTTP process; no production probe routes."""

import os
import socket
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from uuid import uuid4

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from test_authentication import auth_db, client_for, headers, login  # noqa: F401 -- fixtures
from test_authorization import (
    ProbeAdapter,
    grant,
    guarded,
    instance,
    qualification,
)
from test_authorization import (
    permissions_db as permissions_db,  # noqa: PLC0414 -- pytest fixture registration
)

from citong.modules.authorization.models import ResourceRef
from citong.modules.authorization.service import Authorization
from citong.modules.identity.authentication import AuthError

pytestmark = pytest.mark.database


def denied_call(client, db, entered, action="review.decide"):
    with pytest.raises(AuthError) as caught, guarded(client, db, action, lock_attempt=entered):
        pytest.fail("blocked operation must not run")
    return caught.value.code


@pytest.mark.parametrize("deadline", ["session", "qualification", "assignment", "data_use"])
def test_expiration_is_checked_after_resource_lock_wait(permissions_db, deadline):
    db = permissions_db
    with client_for(db) as client:
        login(client, db)
        with db["engine"].begin() as c:
            if deadline == "session":
                expires = c.execute(
                    text(
                        f"UPDATE {db['ns']}.auth_sessions SET absolute_expires_at=clock_timestamp()+interval '2 seconds',idle_expires_at=clock_timestamp()+interval '2 seconds' RETURNING absolute_expires_at"
                    )
                ).scalar_one()
            else:
                table = (
                    "professional_qualifications"
                    if deadline == "qualification"
                    else "resource_authorizations"
                )
                clause = "" if deadline == "qualification" else " WHERE kind=:kind"
                c.execute(
                    text(f"UPDATE {db['ns']}.{table} SET revoked_at=clock_timestamp()" + clause),
                    {"kind": deadline},
                )
                if deadline == "qualification":
                    record_id = qualification(c, db, valid_seconds=2)
                else:
                    record_id = grant(c, db, deadline, valid_seconds=2)
                expires = c.execute(
                    text(f"SELECT valid_until FROM {db['ns']}.{table} WHERE id=:id"),
                    {"id": record_id},
                ).scalar_one()
        entered = Event()
        with db["engine"].connect() as holder, ThreadPoolExecutor(max_workers=1) as pool:
            tx = holder.begin()
            holder.execute(
                text(f"SELECT id FROM {db['ns']}.authz_probe WHERE id=:id FOR UPDATE"),
                {"id": db["resource_a"]},
            )
            future = pool.submit(denied_call, client, db, entered)
            try:
                assert entered.wait(3), "guard did not reach downstream resource lock"
                # Wait for the measured database deadline, not a scheduling guess.
                holder.execute(
                    text(
                        "SELECT pg_sleep(GREATEST(0,extract(epoch FROM (:until-clock_timestamp()))))"
                    ),
                    {"until": expires},
                )
            finally:
                tx.commit()
            assert future.result(timeout=5) == (
                "AUTH_SESSION_INVALID" if deadline == "session" else "AUTH_FORBIDDEN"
            )


def test_changed_resource_after_preview_conflicts_without_mutation(permissions_db):
    db = permissions_db
    with client_for(db) as client:
        login(client, db)
        entered = Event()
        with db["engine"].connect() as holder, ThreadPoolExecutor(max_workers=1) as pool:
            tx = holder.begin()
            holder.execute(
                text(f"UPDATE {db['ns']}.authz_probe SET version=2 WHERE id=:id"),
                {"id": db["resource_a"]},
            )
            future = pool.submit(denied_call, client, db, entered)
            try:
                assert entered.wait(3)
            finally:
                tx.commit()
            assert future.result(timeout=5) == "RESOURCE_VERSION_CONFLICT"
        with db["engine"].connect() as c:
            assert (
                c.execute(text(f"SELECT sum(writes) FROM {db['ns']}.authz_probe")).scalar_one() == 0
            )


@pytest.mark.parametrize("limit", [1, 2])
def test_list_reevaluates_earlier_item_after_later_resource_lock_wait(permissions_db, limit):
    db = permissions_db
    from uuid import UUID

    first = UUID(int=1)
    with db["engine"].begin() as c:
        c.execute(
            text(
                f"INSERT INTO {db['ns']}.authz_probe SELECT :id,project_id,version,allowed_actions,classification,professional_scope,authors_complete,evidence_ready,review_ready,professional_required,collectors,submitters,authors,reviewers,executors,'SIM expiring visibility',0 FROM {db['ns']}.authz_probe WHERE id=:source"
            ),
            {"id": first, "source": db["resource_a"]},
        )
        c.execute(
            text(
                f"UPDATE {db['ns']}.resource_authorizations SET revoked_at=clock_timestamp() WHERE kind='access_scope' AND account_id=:account"
            ),
            {"account": db["ids"]["user"]},
        )
        earlier = grant(c, db, "access_scope", resource=first, valid_seconds=2)
        grant(c, db, "access_scope", resource=db["resource_a"])
        expires = c.execute(
            text(f"SELECT valid_until FROM {db['ns']}.resource_authorizations WHERE id=:id"),
            {"id": earlier},
        ).scalar_one()
    entered = Event()

    class ObservedAdapter(ProbeAdapter):
        def resolve(self, connection, resource_id, *, lock):
            if lock and resource_id == db["resource_a"]:
                entered.set()
            return super().resolve(connection, resource_id, lock=lock)

    with client_for(db) as client:
        login(client, db)
        authz = Authorization(
            client.app.state.authentication, adapters={"probe": ObservedAdapter(db["ns"])}
        )
        with db["engine"].connect() as holder, ThreadPoolExecutor(max_workers=1) as pool:
            tx = holder.begin()
            holder.execute(
                text(f"SELECT id FROM {db['ns']}.authz_probe WHERE id=:id FOR UPDATE"),
                {"id": db["resource_a"]},
            )
            future = pool.submit(
                authz.visible_resources,
                client.cookies.get("citong_dev_session"),
                db["project_a"],
                "evidence.read",
                "probe",
                limit=limit,
            )
            try:
                assert entered.wait(3)
                holder.execute(
                    text(
                        "SELECT pg_sleep(GREATEST(0,extract(epoch FROM (:until-clock_timestamp()))))"
                    ),
                    {"until": expires},
                )
            finally:
                tx.commit()
            decisions = future.result(timeout=5)
            assert [d.resource.ref.id for d in decisions] == [db["resource_a"]]
            assert decisions[0].evaluated_at >= expires


def test_revoke_waits_for_authorized_transaction_then_next_action_denied(permissions_db):
    db = permissions_db
    with client_for(db) as client, ThreadPoolExecutor(max_workers=1) as pool:
        login(client, db)
        attempted = Event()

        def revoke():
            with db["engine"].begin() as c:
                c.execute(text("SET LOCAL lock_timeout='3s'"))
                pid = c.execute(text("SELECT pg_backend_pid()")).scalar_one()
                waiting_pid.append(pid)
                attempted.set()
                c.execute(
                    text(
                        f"UPDATE {db['ns']}.resource_authorizations SET revoked_at=clock_timestamp() WHERE kind='assignment' AND account_id=:account"
                    ),
                    {"account": db["ids"]["user"]},
                )

        waiting_pid = []
        with guarded(client, db, "review.decide") as (c, _):
            future = pool.submit(revoke)
            assert attempted.wait(2)
            deadline = time.monotonic() + 2
            observed = False
            while time.monotonic() < deadline:
                observed = bool(
                    c.execute(
                        text("SELECT cardinality(pg_blocking_pids(:pid))>0"),
                        {"pid": waiting_pid[0]},
                    ).scalar_one()
                )
                if observed:
                    break
                Event().wait(0.01)
            assert observed and not future.done(), (
                "revocation must block on authorization input lock"
            )
            c.execute(
                text(f"UPDATE {db['ns']}.authz_probe SET writes=writes+1 WHERE id=:id"),
                {"id": db["resource_a"]},
            )
        future.result(timeout=4)
        with pytest.raises(AuthError), guarded(client, db, "review.decide"):
            pytest.fail("revoked assignment allowed next action")


def test_empty_list_revalidates_session_after_adapter_wait(permissions_db):
    db = permissions_db
    with client_for(db) as client:
        login(client, db)
        with db["engine"].begin() as c:
            expires = c.execute(
                text(
                    f"UPDATE {db['ns']}.auth_sessions SET absolute_expires_at=clock_timestamp()+interval '1 second',idle_expires_at=clock_timestamp()+interval '1 second' RETURNING absolute_expires_at"
                )
            ).scalar_one()

        class EmptyAfterDeadline(ProbeAdapter):
            def list_ids(self, connection, project_id):
                connection.execute(
                    text(
                        "SELECT pg_sleep(GREATEST(0,extract(epoch FROM (:until-clock_timestamp()))))"
                    ),
                    {"until": expires},
                )
                return []

        authz = Authorization(
            client.app.state.authentication, adapters={"probe": EmptyAfterDeadline(db["ns"])}
        )
        with pytest.raises(AuthError) as caught:
            authz.visible_resources(
                client.cookies.get("citong_dev_session"), db["project_a"], "evidence.read", "probe"
            )
        assert caught.value.code == "AUTH_SESSION_INVALID"


@pytest.mark.parametrize(
    "missing", ["service_credential", "service_scope", "service_membership", "initiator_account"]
)
def test_background_requires_current_service_and_initiator(permissions_db, missing):
    db = permissions_db
    with db["engine"].begin() as c:
        if missing == "service_credential":
            c.execute(
                text(f"UPDATE {db['ns']}.service_credentials SET revoked_at=clock_timestamp()")
            )
        elif missing == "service_scope":
            c.execute(
                text(
                    f"UPDATE {db['ns']}.resource_authorizations SET revoked_at=clock_timestamp() WHERE kind='service_scope'"
                )
            )
        elif missing == "service_membership":
            # Suspending the service's stable identity is independent of its token.
            c.execute(
                text(f"UPDATE {db['ns']}.actor_subjects SET status='disabled' WHERE id=:id"),
                {"id": db["ids"]["worker_subject"]},
            )
        else:
            c.execute(
                text(
                    f"UPDATE {db['ns']}.accounts SET status='disabled',security_version=security_version+1 WHERE id=:id"
                ),
                {"id": db["ids"]["user"]},
            )
    ref = ResourceRef("probe", db["resource_a"])
    with (
        client_for(db) as client,
        pytest.raises(AuthError),
        instance(client, db).job_resources(
            db["service_token"],
            db["ids"]["user"],
            db["project_a"],
            "analysis.request",
            (ref,),
            expected_versions={ref: 1},
        ),
    ):
        pytest.fail("background reused stale authority")


def test_missing_adapter_and_action_fail_closed(permissions_db):
    db = permissions_db
    with client_for(db) as client:
        login(client, db)
        token = client.cookies.get("citong_dev_session")
        for action, ref, expected in (
            (
                "evidence.read",
                ResourceRef("unregistered", uuid4()),
                "AUTHORIZATION_RESOURCE_UNAVAILABLE",
            ),
            (
                "unregistered.action",
                ResourceRef("probe", db["resource_a"]),
                "AUTHORIZATION_ACTION_UNAVAILABLE",
            ),
        ):
            with (
                pytest.raises(AuthError) as caught,
                client.app.state.authorization.resources(token, db["project_a"], action, (ref,)),
            ):
                pytest.fail("unregistered policy passed")
            assert caught.value.code == expected


@pytest.mark.parametrize(
    "table",
    [
        "professional_qualifications",
        "project_appointments",
        "resource_authorizations",
        "service_credentials",
    ],
)
def test_authorization_input_history_cannot_be_rewritten_or_deleted(permissions_db, table):
    db = permissions_db
    for sql in (
        f"DELETE FROM {db['ns']}.{table}",
        f"UPDATE {db['ns']}.{table} SET created_at=clock_timestamp()",
    ):
        with pytest.raises(IntegrityError), db["engine"].begin() as c:
            c.execute(text(sql))


def test_real_tcp_projects_revocation_cross_scope_and_no_probe_routes(permissions_db):
    db = permissions_db
    environment = {key: value for key, value in os.environ.items() if not key.startswith("CITONG_")}
    for name, value in db["settings"].model_dump().items():
        if value is not None:
            environment["CITONG_" + name.upper()] = str(
                value.get_secret_value() if hasattr(value, "get_secret_value") else value
            )
    with socket.socket() as reservation:
        reservation.bind(("127.0.0.1", 0))
        port = reservation.getsockname()[1]
    process = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "uvicorn",
            "citong.main:app",
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
            "--no-proxy-headers",
            "--no-access-log",
            "--log-level",
            "warning",
        ],
        env=environment,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    try:
        with httpx.Client(base_url=f"http://127.0.0.1:{port}", timeout=3) as client:
            for _ in range(60):
                assert process.poll() is None, "loopback_server_exited"
                try:
                    if client.get("/api/health/live").status_code == 200:
                        break
                except httpx.TransportError:
                    pass
                Event().wait(0.1)
            else:
                pytest.fail("loopback_server_start_timeout")
            assert client.get("/api/projects").status_code == 401
            response = client.post(
                "/api/auth/login",
                headers={"Origin": db["settings"].auth_public_origin},
                json={"login_handle": "sim_user", "password": db["password"]},
            )
            assert response.status_code == 200
            csrf = response.json()["csrf_token"]
            assert len(client.get("/api/projects").json()["items"]) == 2
            assert client.get(f"/api/projects/{db['project_a']}/capabilities").status_code == 200
            assert client.get(f"/api/projects/{uuid4()}/capabilities").status_code == 404
            assert not any(
                "test-only" in path for path in client.get("/api/openapi.json").json()["paths"]
            )
            with db["engine"].begin() as c:
                c.execute(
                    text(f"UPDATE {db['ns']}.projects SET status='suspended' WHERE id=:id"),
                    {"id": db["project_a"]},
                )
            assert len(client.get("/api/projects").json()["items"]) == 1
            assert client.get(f"/api/projects/{db['project_a']}/capabilities").status_code == 404
            assert client.post("/api/auth/logout", headers=headers(csrf)).status_code == 204
            assert client.get("/api/projects").status_code == 401
    finally:
        process.terminate()
        stdout, stderr = process.communicate(timeout=10)
        assert db["password"] not in stdout + stderr
        assert db["service_token"] not in stdout + stderr
