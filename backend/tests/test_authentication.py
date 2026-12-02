"""Real PostgreSQL and HTTP authentication boundaries, including concurrent revocation."""

import base64
import hashlib
import os
import secrets
import socket
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from threading import Barrier, Event
from uuid import uuid4

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy import event, text
from sqlalchemy.exc import OperationalError

from citong.infrastructure.database import isolated_test_schema
from citong.main import create_app
from citong.migrations import migrate
from citong.modules.identity import authentication as auth_module
from citong.modules.identity.authentication import HASHER, AuthError
from citong.settings import Settings

ORIGIN = "http://127.0.0.1:5173"


def key():
    return base64.b64encode(secrets.token_bytes(32)).decode("ascii")


@pytest.fixture
def auth_db():
    path = os.environ.get("CITONG_TEST_ENV_FILE")
    if not path:
        pytest.skip("Authentication integration requires explicit PostgreSQL CITONG_TEST_ENV_FILE")
    initial = Settings(_env_file=path)
    assert initial.app_env == "test"
    with isolated_test_schema(initial) as (schema, engine):
        migrate(initial, schema=schema, revision="0004")
        settings = Settings(
            _env_file=None,
            app_env="test",
            database_url=initial.database_url,
            auth_enabled=True,
            auth_schema=schema,
            auth_csrf_key=key(),
            auth_rate_key=key(),
            auth_handle_limit=100,
            auth_peer_limit=1000,
        )
        ids = {
            name: uuid4()
            for name in ("user", "admin", "other", "user_subject", "admin_subject", "other_subject")
        }
        password = secrets.token_urlsafe(24)
        ns = '"' + schema + '"'
        with engine.begin() as connection:
            for name in ("user", "admin", "other"):
                connection.execute(
                    text(
                        f"INSERT INTO {ns}.actor_subjects (id,subject_kind) VALUES (:id,'person')"
                    ),
                    {"id": ids[name + "_subject"]},
                )
                connection.execute(
                    text(
                        f"INSERT INTO {ns}.accounts (id,actor_subject_id,login_handle,display_name) VALUES (:id,:subject,:handle,:handle)"
                    ),
                    {"id": ids[name], "subject": ids[name + "_subject"], "handle": "sim_" + name},
                )
                connection.execute(
                    text(
                        f"INSERT INTO {ns}.account_credentials(account_id,password_hash) VALUES (:id,:hash)"
                    ),
                    {"id": ids[name], "hash": HASHER.hash(password)},
                )
            for name in ("admin", "other"):
                connection.execute(
                    text(
                        f"INSERT INTO {ns}.platform_role_grants(account_id,role_code,granted_by_account_id,reason) VALUES (:id,'PLATFORM_ADMIN',:id,'SIM test grant')"
                    ),
                    {"id": ids[name]},
                )
        yield {
            "settings": settings,
            "schema": schema,
            "engine": engine,
            "ids": ids,
            "password": password,
            "ns": ns,
        }


@contextmanager
def client_for(db, **overrides):
    # Revalidate overrides, rather than bypassing configuration checks with model_copy.
    values = db["settings"].model_dump()
    values.update(overrides)
    app = create_app(Settings(_env_file=None, **values))
    with TestClient(
        app, base_url="https://testserver" if values["auth_secure_cookie"] else "http://testserver"
    ) as client:
        yield client


def login(client, db, name="user", password=None):
    result = client.post(
        "/api/auth/login",
        headers={"Origin": client.app.state.settings.auth_public_origin},
        json={"login_handle": "sim_" + name, "password": password or db["password"]},
    )
    assert result.status_code == 200, result.status_code
    return result.json()["csrf_token"]


def headers(csrf, origin=ORIGIN):
    return {"Origin": origin, "X-CSRF-Token": csrf}


def count(db, table):
    with db["engine"].connect() as connection:
        return connection.execute(text(f"SELECT count(*) FROM {db['ns']}.{table}")).scalar_one()


def test_configuration_fail_closed_and_secrets_repr():
    good = {
        "app_env": "test",
        "database_url": "postgresql://127.0.0.1/citong_test",
        "auth_enabled": True,
        "auth_csrf_key": key(),
        "auth_rate_key": key(),
    }
    assert Settings(_env_file=None, **good).auth_enabled
    for changes in (
        {"auth_csrf_key": None},
        {"auth_csrf_key": "too-short"},
        {"auth_rate_key": good["auth_csrf_key"]},
        {"auth_public_origin": "http://example.com"},
        {"auth_secure_cookie": True},
        {"auth_public_origin": "http://127.0.0.1:5173/path"},
        {"auth_idle_seconds": 99, "auth_absolute_seconds": 1},
        {"auth_schema": "public"},
    ):
        with pytest.raises(ValidationError):
            Settings(_env_file=None, **(good | changes))
    settings = Settings(_env_file=None, **good, model_api_key=secrets.token_urlsafe(32))
    assert settings.model_api_key.get_secret_value() not in repr(settings)
    try:
        Settings(_env_file=None, **(good | {"auth_public_origin": "http://remote.test"}))
    except ValidationError as exc:
        assert good["auth_csrf_key"] not in str(exc)
        assert good["auth_rate_key"] not in str(exc)
    with TestClient(create_app(Settings(_env_file=None, app_env="test"))) as client:
        assert client.get("/api/auth/session").status_code == 503


@pytest.mark.database
def test_login_session_cookie_hash_and_logout(auth_db):
    db = auth_db
    with client_for(db) as client:
        csrf = login(client, db)
        token = client.cookies.get("citong_dev_session")
        assert len(token) == 43
        current = client.get("/api/auth/session")
        assert current.status_code == 200
        assert token not in current.text
        assert current.headers["cache-control"] == "no-store"
        with db["engine"].connect() as connection:
            row = connection.execute(
                text(f"SELECT token_digest,security_version FROM {db['ns']}.auth_sessions")
            ).one()
            assert row.token_digest == hashlib.sha256(token.encode()).hexdigest()
            assert row.security_version == 1
        result = client.post("/api/auth/logout", headers=headers(csrf))
        assert result.status_code == 204
        assert not result.content
        assert "HttpOnly" in result.headers["set-cookie"]
        assert "SameSite=lax" in result.headers["set-cookie"]
        assert "Path=/" in result.headers["set-cookie"]
        assert "Domain=" not in result.headers["set-cookie"]
        client.cookies.set("citong_dev_session", token)
        assert client.get("/api/auth/session").status_code == 401


@pytest.mark.database
def test_bad_unknown_disabled_and_no_credential_are_uniform(auth_db, monkeypatch):
    db = auth_db
    observed = []
    original = auth_module.verify_password

    def verify(encoded, value):
        observed.append(encoded.startswith("$argon2id$"))
        return original(encoded, value)

    monkeypatch.setattr(auth_module, "verify_password", verify)
    errors = []
    with client_for(db) as client:
        for name in ("user", "missing"):
            response = client.post(
                "/api/auth/login",
                headers={"Origin": ORIGIN},
                json={"login_handle": "sim_" + name, "password": secrets.token_urlsafe(20)},
            )
            errors.append((response.status_code, response.json()["error"]))
        with db["engine"].begin() as connection:
            connection.execute(
                text(
                    f"UPDATE {db['ns']}.accounts SET status='disabled',security_version=2 WHERE id=:id"
                ),
                {"id": db["ids"]["user"]},
            )
            connection.execute(
                text(f"DELETE FROM {db['ns']}.account_credentials WHERE account_id=:id"),
                {"id": db["ids"]["other"]},
            )
        for name in ("user", "other"):
            response = client.post(
                "/api/auth/login",
                headers={"Origin": ORIGIN},
                json={"login_handle": "sim_" + name, "password": db["password"]},
            )
            errors.append((response.status_code, response.json()["error"]))
        assert len(observed) == 4 and all(observed)
        assert all(value == errors[0] for value in errors)
        assert errors[0][0] == 401
        assert count(db, "auth_sessions") == 0


@pytest.mark.database
def test_validation_never_echoes_values_or_unknown_field_names(auth_db, caplog):
    sentinel = "SYNTHETIC_" + secrets.token_hex(16)
    with client_for(auth_db, model_api_key=sentinel) as client:
        payloads = [
            {"login_handle": "sim_user", "password": ""},
            {"login_handle": "sim_user", "password": sentinel * 10},
            {"login_handle": "sim_user", "password": {sentinel: sentinel}},
            {"login_handle": "sim_user", "password": [sentinel]},
            {"login_handle": "sim_user", "password": 2345},
            {"login_handle": sentinel + " ", "password": sentinel},
            {"login_handle": "sim_user", "password": sentinel, sentinel: sentinel},
        ]
        for payload in payloads:
            response = client.post("/api/auth/login", headers={"Origin": ORIGIN}, json=payload)
            assert response.status_code == 422
            assert sentinel not in response.text
            assert "input" not in response.text and "context" not in response.text
        response = client.post(
            "/api/auth/login",
            headers={"Origin": ORIGIN, "Content-Type": "application/json"},
            content='{"password":"' + sentinel,
        )
        assert response.status_code == 422 and sentinel not in response.text
        short = client.post(
            "/api/auth/login",
            headers={"Origin": ORIGIN},
            json={"login_handle": "sim_user", "password": "x"},
        )
        assert short.status_code == 401
        for path in ("/api/openapi.json", "/api/auth/session", "/api/health/live"):
            assert sentinel not in client.get(path).text
    assert sentinel not in caplog.text
    assert auth_db["password"] not in caplog.text


@pytest.mark.database
def test_origin_csrf_content_type_and_chunked_limit(auth_db):
    db = auth_db
    with client_for(db) as client, client_for(db) as other:
        for origin in (
            "null",
            "http://127.0.0.1:5173.attacker.test",
            "http://127.0.0.1:5174",
            "https://127.0.0.1:5173",
            "http://attacker.test",
            "",
            ORIGIN + "/",
        ):
            response = client.post(
                "/api/auth/login",
                headers={"Origin": origin},
                json={"login_handle": "sim_user", "password": db["password"]},
            )
            assert response.status_code == 403
        assert client.post("/api/auth/login", json={}).status_code == 403
        assert (
            client.post(
                "/api/auth/login", headers=[("Origin", ORIGIN), ("Origin", ORIGIN)], json={}
            ).status_code
            == 403
        )
        assert (
            client.post(
                "/api/auth/login", headers={"Origin": ORIGIN}, data={"password": "x"}
            ).status_code
            == 415
        )
        assert (
            client.post(
                "/api/auth/login",
                headers={"Origin": ORIGIN, "Content-Type": "application/json"},
                content=iter([b"x" * 9000, b"y" * 9000]),
            ).status_code
            == 413
        )
        csrf = login(client, db)
        other_csrf = login(other, db)
        for value in (None, "bad", other_csrf):
            supplied = {"Origin": ORIGIN} if value is None else headers(value)
            assert client.post("/api/auth/logout", headers=supplied).status_code == 403
        assert client.get("/api/auth/session").status_code == 200
        assert (
            client.post(
                "/api/auth/logout", headers={"Referer": ORIGIN + "/console", "X-CSRF-Token": csrf}
            ).status_code
            == 204
        )


@pytest.mark.database
def test_secure_cookie_rotation_and_alternate_transport_rejected(auth_db):
    db = auth_db
    with client_for(
        db, auth_public_origin="https://example.test", auth_secure_cookie=True
    ) as client:
        first = client.post(
            "/api/auth/login",
            headers={"Origin": "https://example.test"},
            json={"login_handle": "sim_user", "password": db["password"]},
        )
        assert first.status_code == 200
        assert "__Host-citong_session=" in first.headers["set-cookie"]
        assert all(
            attribute in first.headers["set-cookie"]
            for attribute in ("Secure", "HttpOnly", "SameSite=lax", "Path=/")
        )
        assert "Domain=" not in first.headers["set-cookie"]
        old = client.cookies.get("__Host-citong_session")
        login(client, db)
        assert old != client.cookies.get("__Host-citong_session")
        client.cookies.clear()
        assert (
            client.get(
                "/api/auth/session",
                params={"token": old},
                headers={"Authorization": "Bearer " + old},
            ).status_code
            == 401
        )
        client.cookies.set("__Host-citong_session", old)
        assert client.get("/api/auth/session").status_code == 401


@pytest.mark.database
@pytest.mark.parametrize("kind", ["idle", "absolute", "subject", "version"])
def test_expiry_subject_and_version_reject_old_sessions(auth_db, kind):
    db = auth_db
    with client_for(db) as client:
        login(client, db)
        with db["engine"].begin() as connection:
            if kind in {"idle", "absolute"}:
                assignment = (
                    ",absolute_expires_at=clock_timestamp()-interval '1 second'"
                    if kind == "absolute"
                    else ""
                )
                connection.execute(
                    text(
                        f"UPDATE {db['ns']}.auth_sessions SET created_at=clock_timestamp()-interval '10 seconds',last_seen_at=clock_timestamp()-interval '5 seconds',idle_expires_at=clock_timestamp()-interval '2 seconds'{assignment}"
                    )
                )
            elif kind == "subject":
                connection.execute(
                    text(f"UPDATE {db['ns']}.actor_subjects SET status='disabled' WHERE id=:id"),
                    {"id": db["ids"]["user_subject"]},
                )
            else:
                connection.execute(
                    text(
                        f"UPDATE {db['ns']}.accounts SET security_version=security_version+1 WHERE id=:id"
                    ),
                    {"id": db["ids"]["user"]},
                )
        assert client.get("/api/auth/session").status_code == 401


@pytest.mark.database
def test_admin_disable_restore_revoke_and_no_project_role_shortcut(auth_db):
    db = auth_db
    with client_for(db) as user, client_for(db) as admin:
        user_csrf = login(user, db)
        admin_csrf = login(admin, db, "admin")
        target = "/api/accounts/" + str(db["ids"]["user"])
        body = {"status": "disabled", "expected_security_version": 1, "reason": "SIM disable"}
        assert (
            user.patch(target + "/status", headers=headers(user_csrf), json=body).status_code == 403
        )
        assert (
            admin.patch(target + "/status", headers=headers(admin_csrf), json=body).status_code
            == 200
        )
        assert user.get("/api/auth/session").status_code == 401
        assert (
            admin.patch(target + "/status", headers=headers(admin_csrf), json=body).status_code
            == 409
        )
        assert (
            admin.patch(
                target + "/status",
                headers=headers(admin_csrf),
                json={**body, "status": "active", "expected_security_version": 2},
            ).status_code
            == 200
        )
        assert user.get("/api/auth/session").status_code == 401
        login(user, db)
        assert (
            admin.post(
                target + "/revoke-sessions",
                headers=headers(admin_csrf),
                json={"expected_security_version": 3, "reason": "SIM revoke"},
            ).status_code
            == 204
        )
        assert user.get("/api/auth/session").status_code == 401
        self_path = "/api/accounts/" + str(db["ids"]["admin"]) + "/status"
        assert admin.patch(self_path, headers=headers(admin_csrf), json=body).status_code == 409
        with db["engine"].connect() as connection:
            events = (
                connection.execute(
                    text(
                        f"SELECT details FROM {db['ns']}.auth_security_events WHERE event_code='account_status' ORDER BY created_at"
                    )
                )
                .scalars()
                .all()
            )
            assert [value["version"] for value in events] == [2, 3]


@pytest.mark.database
def test_password_hash_salts_change_and_recent_reauthentication(auth_db):
    db = auth_db
    with db["engine"].connect() as connection:
        hashes = (
            connection.execute(text(f"SELECT password_hash FROM {db['ns']}.account_credentials"))
            .scalars()
            .all()
        )
        assert len(set(hashes)) == 3
        assert all(value.startswith("$argon2id$v=19$m=19456,t=2,p=1$") for value in hashes)
    with client_for(db) as client, client_for(db) as other:
        csrf = login(client, db)
        login(other, db)
        replacement = secrets.token_urlsafe(24)
        assert (
            client.post(
                "/api/auth/password",
                headers=headers(csrf),
                json={"current_password": "incorrect", "new_password": replacement},
            ).status_code
            == 401
        )
        result = client.post(
            "/api/auth/password",
            headers=headers(csrf),
            json={"current_password": db["password"], "new_password": replacement},
        )
        assert result.status_code == 204
        assert other.get("/api/auth/session").status_code == 401
        assert (
            client.post(
                "/api/auth/login",
                headers={"Origin": ORIGIN},
                json={"login_handle": "sim_user", "password": db["password"]},
            ).status_code
            == 401
        )
        csrf = login(client, db, password=replacement)
        with db["engine"].begin() as connection:
            connection.execute(
                text(
                    f"UPDATE {db['ns']}.auth_sessions SET created_at=created_at-interval '10 minutes' WHERE revoked_at IS NULL"
                )
            )
        result = client.post(
            "/api/auth/password",
            headers=headers(csrf),
            json={"current_password": replacement, "new_password": secrets.token_urlsafe(24)},
        )
        assert (
            result.status_code == 401 and result.json()["error"]["code"] == "AUTH_REAUTH_REQUIRED"
        )


@pytest.mark.database
def test_cross_instance_session_restart_and_throttling(auth_db):
    db = auth_db
    with client_for(db) as first:
        login(first, db)
        value = first.cookies.get("citong_dev_session")
    with client_for(db) as second:
        second.cookies.set("citong_dev_session", value)
        result = second.get("/api/auth/session")
        assert result.status_code == 200
        assert (
            second.post(
                "/api/auth/logout", headers=headers(result.json()["csrf_token"])
            ).status_code
            == 204
        )
    with client_for(db) as third:
        third.cookies.set("citong_dev_session", value)
        assert third.get("/api/auth/session").status_code == 401
    with db["engine"].begin() as connection:
        connection.execute(text(f"DELETE FROM {db['ns']}.auth_rate_buckets"))
    with (
        client_for(db, auth_handle_limit=2) as first,
        client_for(db, auth_handle_limit=2) as second,
    ):
        barrier = Barrier(6)

        def attempt(index):
            barrier.wait(timeout=5)
            client = first if index % 2 else second
            response = client.post(
                "/api/auth/login",
                headers={"Origin": ORIGIN, "X-Forwarded-For": "untrusted-" + str(index)},
                json={"login_handle": "sim_missing", "password": secrets.token_urlsafe(20)},
            )
            return response.status_code, response.headers.get("Retry-After")

        with ThreadPoolExecutor(max_workers=6) as pool:
            results = list(pool.map(attempt, range(6)))
        assert [code for code, _ in results].count(401) == 2
        assert [code for code, _ in results].count(429) == 4
        assert all(int(retry) >= 1 for code, retry in results if code == 429)
    with client_for(db, auth_handle_limit=2) as restarted:
        assert (
            restarted.post(
                "/api/auth/login",
                headers={"Origin": ORIGIN},
                json={"login_handle": "sim_missing", "password": "x"},
            ).status_code
            == 429
        )
        with db["engine"].begin() as connection:
            connection.execute(
                text(
                    f"UPDATE {db['ns']}.auth_rate_buckets SET window_started_at=clock_timestamp()-interval '2 days',expires_at=clock_timestamp()-interval '1 day'"
                )
            )
        assert (
            restarted.post(
                "/api/auth/login",
                headers={"Origin": ORIGIN},
                json={"login_handle": "sim_missing", "password": "x"},
            ).status_code
            == 401
        )


@pytest.mark.database
def test_peer_throttle_applies_across_handles_and_ignores_forwarded(auth_db):
    db = auth_db
    with client_for(db, auth_peer_limit=2) as client:
        codes = []
        for index in range(4):
            result = client.post(
                "/api/auth/login",
                headers={"Origin": ORIGIN, "X-Forwarded-For": "198.51.100." + str(index)},
                json={"login_handle": "missing_" + str(index), "password": "x"},
            )
            codes.append(result.status_code)
        assert codes == [401, 401, 429, 429]


@pytest.mark.database
@pytest.mark.parametrize("locked_resource", ["subject", "grant", "account", "expiry"])
def test_real_lock_wait_rechecks_revocation_and_wall_clock(auth_db, locked_resource):
    db = auth_db
    with client_for(db) as client:
        csrf = login(client, db, "admin")
        instance = client.app.state.authentication
        entered = Event()
        marker = {
            "subject": ".actor_subjects s",
            "grant": ".platform_role_grants WHERE",
            "account": ".accounts WHERE id=ANY",
            "expiry": ".accounts WHERE id=ANY",
        }[locked_resource]

        def observe(connection, cursor, statement, parameters, context, many):
            if marker in statement and ("FOR UPDATE" in statement or "FOR SHARE" in statement):
                entered.set()

        event.listen(instance.engine, "before_cursor_execute", observe)
        try:
            with db["engine"].connect() as blocker:
                tx = blocker.begin()
                if locked_resource == "subject":
                    blocker.execute(
                        text(
                            f"UPDATE {db['ns']}.actor_subjects SET status='disabled' WHERE id=:id"
                        ),
                        {"id": db["ids"]["admin_subject"]},
                    )
                elif locked_resource == "grant":
                    blocker.execute(
                        text(
                            f"UPDATE {db['ns']}.platform_role_grants SET revoked_at=clock_timestamp() WHERE account_id=:id"
                        ),
                        {"id": db["ids"]["admin"]},
                    )
                else:
                    if locked_resource == "expiry":
                        # Commit deadline before taking the lock in a separate transaction.
                        tx.rollback()
                        with db["engine"].begin() as deadline:
                            deadline.execute(
                                text(
                                    f"UPDATE {db['ns']}.auth_sessions SET idle_expires_at=clock_timestamp()+interval '700 milliseconds'"
                                )
                            )
                        tx = blocker.begin()
                        blocker.execute(
                            text(f"SELECT id FROM {db['ns']}.accounts WHERE id=:id FOR UPDATE"),
                            {"id": db["ids"]["admin"]},
                        )
                    else:
                        blocker.execute(
                            text(
                                f"UPDATE {db['ns']}.accounts SET status='disabled',security_version=security_version+1 WHERE id=:id"
                            ),
                            {"id": db["ids"]["admin"]},
                        )
                with ThreadPoolExecutor(max_workers=1) as pool:
                    future = pool.submit(
                        client.patch,
                        "/api/accounts/" + str(db["ids"]["user"]) + "/status",
                        headers=headers(csrf),
                        json={
                            "status": "disabled",
                            "expected_security_version": 1,
                            "reason": "SIM race",
                        },
                    )
                    assert entered.wait(5)
                    assert not future.done()
                    if locked_resource == "expiry":
                        time.sleep(0.8)
                    tx.commit()
                    result = future.result(timeout=10)
                assert result.status_code == (403 if locked_resource == "grant" else 401)
            with db["engine"].connect() as connection:
                assert (
                    connection.execute(
                        text(f"SELECT status FROM {db['ns']}.accounts WHERE id=:id"),
                        {"id": db["ids"]["user"]},
                    ).scalar_one()
                    == "active"
                )
        finally:
            event.remove(instance.engine, "before_cursor_execute", observe)


@pytest.mark.database
def test_sensitive_write_before_revoke_commits_in_lock_order(auth_db):
    db = auth_db
    with client_for(db) as client:
        login(client, db)
        instance = client.app.state.authentication
        value = client.cookies.get("citong_dev_session")
        with db["engine"].begin() as connection:
            connection.execute(
                text(f"CREATE TABLE {db['ns']}.auth_test_probe (id integer PRIMARY KEY)")
            )
        started = Event()

        def disable():
            with db["engine"].begin() as connection:
                started.set()
                connection.execute(
                    text(
                        f"UPDATE {db['ns']}.accounts SET status='disabled',security_version=security_version+1 WHERE id=:id"
                    ),
                    {"id": db["ids"]["user"]},
                )

        with ThreadPoolExecutor(max_workers=1) as pool:
            with instance.transaction() as connection:
                identity = instance.locked_identity(connection, value)
                assert identity.account_id == db["ids"]["user"]
                future = pool.submit(disable)
                assert started.wait(5)
                connection.execute(text(f"INSERT INTO {db['ns']}.auth_test_probe VALUES (1)"))
                assert not future.done()
            future.result(timeout=10)
        assert count(db, "auth_test_probe") == 1
        assert client.get("/api/auth/session").status_code == 401
        with pytest.raises(AuthError), instance.transaction() as connection:
            instance.locked_identity(connection, value)
            connection.execute(text(f"INSERT INTO {db['ns']}.auth_test_probe VALUES (2)"))
        assert count(db, "auth_test_probe") == 1


@pytest.mark.database
def test_disable_during_password_verify_cannot_issue_session(auth_db, monkeypatch):
    db = auth_db
    original = auth_module.verify_password

    def verify(encoded, value):
        result = original(encoded, value)
        with db["engine"].begin() as connection:
            connection.execute(
                text(
                    f"UPDATE {db['ns']}.accounts SET status='disabled',security_version=security_version+1 WHERE id=:id"
                ),
                {"id": db["ids"]["user"]},
            )
        return result

    monkeypatch.setattr(auth_module, "verify_password", verify)
    with client_for(db) as client:
        result = client.post(
            "/api/auth/login",
            headers={"Origin": ORIGIN},
            json={"login_handle": "sim_user", "password": db["password"]},
        )
        assert result.status_code == 401
        assert count(db, "auth_sessions") == 0


@pytest.mark.database
def test_database_failure_and_recovery_never_serialize_exception(auth_db, monkeypatch, caplog):
    db = auth_db
    sentinel = "SYNTHETIC_EXCEPTION_" + secrets.token_hex(16)
    with client_for(db) as client:
        login(client, db)
        instance = client.app.state.authentication
        original = instance.engine.begin

        def unavailable():
            raise OperationalError(sentinel, {"password": sentinel}, RuntimeError(sentinel))

        monkeypatch.setattr(instance.engine, "begin", unavailable)
        for method, path, kwargs in (
            (client.get, "/api/auth/session", {}),
            (
                client.post,
                "/api/auth/login",
                {
                    "headers": {"Origin": ORIGIN},
                    "json": {"login_handle": "sim_user", "password": db["password"]},
                },
            ),
        ):
            result = method(path, **kwargs)
            assert result.status_code == 503 and sentinel not in result.text
        monkeypatch.setattr(instance.engine, "begin", original)
        assert client.get("/api/auth/session").status_code == 200
    assert sentinel not in caplog.text and db["password"] not in caplog.text


@pytest.mark.database
def test_offline_reset_and_prune_keep_security_events(auth_db):
    db = auth_db
    with client_for(db) as client:
        login(client, db)
        instance = client.app.state.authentication
        instance.set_credential(db["ids"]["user"], secrets.token_urlsafe(24))
        assert client.get("/api/auth/session").status_code == 401
        prior_events = count(db, "auth_security_events")
        with db["engine"].begin() as connection:
            connection.execute(
                text(
                    f"UPDATE {db['ns']}.auth_sessions SET created_at=created_at-interval '3 days',last_seen_at=last_seen_at-interval '3 days',idle_expires_at=idle_expires_at-interval '3 days',absolute_expires_at=absolute_expires_at-interval '3 days'"
                )
            )
            connection.execute(
                text(
                    f"UPDATE {db['ns']}.auth_rate_buckets SET window_started_at=window_started_at-interval '3 days',expires_at=expires_at-interval '3 days'"
                )
            )
        pruned = instance.prune()
        assert pruned["expired_sessions"] == 1 and pruned["expired_buckets"] == 2
        assert count(db, "auth_security_events") == prior_events


@pytest.mark.database
def test_auth_migration_round_trip_is_explicit_0004(auth_db):
    db = auth_db
    # Disposable owned schema only; current repository head may have later modules.
    migrate(
        db["settings"],
        schema=db["schema"],
        direction="downgrade",
        revision="0003",
        allow_test_downgrade=True,
    )
    with db["engine"].connect() as connection:
        assert (
            connection.execute(
                text("SELECT to_regclass(:name)"), {"name": db["schema"] + ".auth_sessions"}
            ).scalar_one()
            is None
        )
        assert (
            connection.execute(text(f"SELECT count(*) FROM {db['ns']}.accounts")).scalar_one() == 3
        )
    migrate(db["settings"], schema=db["schema"], revision="0004")
    assert count(db, "auth_sessions") == 0


@pytest.mark.database
def test_real_loopback_http_process_does_not_leak_keys(auth_db):
    """A real uvicorn process and TCP requests, separate from TestClient checks."""
    db = auth_db
    sentinel = "SYNTHETIC_SERVER_KEY_" + secrets.token_hex(16)
    environment = {key: value for key, value in os.environ.items() if not key.startswith("CITONG_")}
    values = db["settings"].model_dump()
    values["model_api_key"] = sentinel
    for name, value in values.items():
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
            ready = False
            for _ in range(60):
                assert process.poll() is None, "loopback_server_exited"
                try:
                    ready = client.get("/api/health/live").status_code == 200
                except httpx.TransportError:
                    pass
                if ready:
                    break
                time.sleep(0.1)
            assert ready, "loopback_server_start_timeout"
            response = client.post(
                "/api/auth/login",
                headers={"Origin": ORIGIN},
                json={"login_handle": "sim_user", "password": db["password"]},
            )
            assert response.status_code == 200
            csrf = response.json()["csrf_token"]
            assert "HttpOnly" in response.headers["set-cookie"]
            assert sentinel not in response.text
            assert client.get("/api/auth/session").status_code == 200
            invalid = client.post(
                "/api/auth/login",
                headers={"Origin": ORIGIN},
                json={"login_handle": "sim_user", "password": {sentinel: sentinel}},
            )
            assert invalid.status_code == 422 and sentinel not in invalid.text
            assert sentinel not in client.get("/api/openapi.json").text
            assert client.post("/api/auth/logout", headers=headers(csrf)).status_code == 204
            assert client.get("/api/auth/session").status_code == 401
    finally:
        process.terminate()
        stdout, stderr = process.communicate(timeout=10)
        assert sentinel not in stdout + stderr
        assert db["password"] not in stdout + stderr
