"""Database-backed opaque sessions; no project authorization is implied.

Use locked_identity inside the SAME transaction as a protected mutation. It locks
subjects, accounts, credentials, session and (for platform actions) grant rows.
Authorization expiry uses a fresh database wall clock after the last lock wait.
"""

import base64
import hashlib
import hmac
import json
import math
import re
import secrets
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import timedelta
from uuid import UUID, uuid4

from argon2 import PasswordHasher, Type
from argon2.exceptions import InvalidHashError, VerificationError
from sqlalchemy import text

from citong.infrastructure.database import database_engine
from citong.modules.identity.repository import _schema

TOKEN = re.compile(r"[A-Za-z0-9_-]{43}\Z")
HASHER = PasswordHasher(
    time_cost=2, memory_cost=19456, parallelism=1, hash_len=32, salt_len=16, type=Type.ID
)


class AuthError(Exception):
    def __init__(self, code, status=401, retry_after=None):
        self.code = code
        self.status = status
        self.retry_after = retry_after
        super().__init__(code)


@dataclass(frozen=True)
class Identity:
    account_id: UUID
    actor_subject_id: UUID
    display_name: str
    security_version: int
    session_id: UUID
    created_at: object
    absolute_expires_at: object

    def public(self):
        return {
            "id": str(self.account_id),
            "actor_subject_id": str(self.actor_subject_id),
            "display_name": self.display_name,
        }


def digest_token(token):
    if not isinstance(token, str) or not TOKEN.fullmatch(token):
        raise AuthError("AUTH_SESSION_INVALID")
    return hashlib.sha256(token.encode("ascii")).hexdigest()


def verify_password(encoded, password):
    try:
        return HASHER.verify(encoded, password)
    except (VerificationError, InvalidHashError):
        return False


def validate_new_password(password):
    if not isinstance(password, str) or not 15 <= len(password) <= 128:
        raise AuthError("AUTH_PASSWORD_POLICY", 422)
    if len(password.encode("utf-8")) > 1024:
        raise AuthError("AUTH_PASSWORD_POLICY", 422)


class Authentication:
    def __init__(self, settings):
        self.settings = settings
        self.engine = database_engine(settings)
        self.ns = _schema(settings.auth_schema)
        self.csrf_key = base64.b64decode(settings.auth_csrf_key.get_secret_value())
        self.rate_key = base64.b64decode(settings.auth_rate_key.get_secret_value())
        self.dummy_hash = HASHER.hash(secrets.token_urlsafe(32))

    @contextmanager
    def transaction(self):
        with self.engine.begin() as connection:
            connection.execute(text("SET LOCAL lock_timeout = '5s'"))
            connection.execute(text("SET LOCAL statement_timeout = '10s'"))
            yield connection

    def csrf(self, token):
        digest_token(token)
        value = hmac.digest(self.csrf_key, b"citong-csrf-v1\0" + token.encode("ascii"), "sha256")
        return base64.urlsafe_b64encode(value).decode("ascii").rstrip("=")

    def verify_csrf(self, token, supplied):
        if not isinstance(supplied, str) or not TOKEN.fullmatch(supplied):
            raise AuthError("AUTH_CSRF_REJECTED", 403)
        if not hmac.compare_digest(self.csrf(token), supplied):
            raise AuthError("AUTH_CSRF_REJECTED", 403)

    def event(self, connection, event, request_id, *, actor=None, target=None, details=None):
        # Call sites build fixed dictionaries. Never accept arbitrary request metadata.
        connection.execute(
            text(
                f"INSERT INTO {self.ns}.auth_security_events "
                "(event_code,actor_account_id,target_account_id,request_id,details) "
                "VALUES (:event,:actor,:target,:request,CAST(:details AS jsonb))"
            ),
            {
                "event": event,
                "actor": actor,
                "target": target,
                "request": request_id,
                "details": json.dumps(details or {}),
            },
        )

    def throttle(self, handle, peer):
        limits = [
            (
                "login_handle",
                handle,
                self.settings.auth_handle_limit,
                self.settings.auth_handle_window,
            ),
            ("peer", peer, self.settings.auth_peer_limit, self.settings.auth_peer_window),
        ]
        retry = 0
        with self.transaction() as connection:
            for scope, key, limit, window in limits:
                hashed = hmac.digest(
                    self.rate_key, (scope + "\0" + key).encode("utf-8"), "sha256"
                ).hex()
                row = connection.execute(
                    text(
                        f"INSERT INTO {self.ns}.auth_rate_buckets AS bucket "
                        "(scope,key_digest,window_started_at,attempts,expires_at) "
                        "VALUES (:scope,:key,clock_timestamp(),1,clock_timestamp()+:window*interval '1 second') "
                        "ON CONFLICT (scope,key_digest) DO UPDATE SET "
                        "attempts=CASE WHEN bucket.expires_at<=clock_timestamp() THEN 1 ELSE bucket.attempts+1 END, "
                        "window_started_at=CASE WHEN bucket.expires_at<=clock_timestamp() THEN clock_timestamp() ELSE bucket.window_started_at END, "
                        "expires_at=CASE WHEN bucket.expires_at<=clock_timestamp() THEN clock_timestamp()+:window*interval '1 second' ELSE bucket.expires_at END "
                        "RETURNING attempts,expires_at-clock_timestamp() AS remaining"
                    ),
                    {"scope": scope, "key": hashed, "window": window},
                ).one()
                if row.attempts > limit:
                    retry = max(retry, max(1, math.ceil(row.remaining.total_seconds())))
        # Commit consumed budgets even on rejection; rollback must not reset throttling.
        if retry:
            raise AuthError("AUTH_RATE_LIMITED", 429, retry)

    def lock_accounts(self, connection, account_ids):
        ids = sorted(set(account_ids), key=str)
        subjects = (
            connection.execute(
                text(
                    f"SELECT s.id,s.status FROM {self.ns}.actor_subjects s "
                    f"WHERE s.id IN (SELECT actor_subject_id FROM {self.ns}.accounts WHERE id=ANY(:ids)) "
                    "ORDER BY s.id FOR UPDATE"
                ),
                {"ids": ids},
            )
            .mappings()
            .all()
        )
        accounts = (
            connection.execute(
                text(f"SELECT * FROM {self.ns}.accounts WHERE id=ANY(:ids) ORDER BY id FOR UPDATE"),
                {"ids": ids},
            )
            .mappings()
            .all()
        )
        credentials = (
            connection.execute(
                text(
                    f"SELECT * FROM {self.ns}.account_credentials WHERE account_id=ANY(:ids) "
                    "ORDER BY account_id FOR UPDATE"
                ),
                {"ids": ids},
            )
            .mappings()
            .all()
        )
        return (
            {row["id"]: row for row in accounts},
            {row["id"]: row for row in subjects},
            {row["account_id"]: row for row in credentials},
        )

    def locked_identity(self, connection, token, *, extra_accounts=(), admin=False, recent=False):
        """Final identity check in caller's transaction; callers must keep locks to commit."""
        hashed = digest_token(token)
        session = (
            connection.execute(
                text(f"SELECT * FROM {self.ns}.auth_sessions WHERE token_digest=:token"),
                {"token": hashed},
            )
            .mappings()
            .one_or_none()
        )
        if session is None:
            raise AuthError("AUTH_SESSION_INVALID")
        if admin:
            # Serialize platform management to make last-admin checks deterministic.
            connection.execute(
                text("SELECT pg_advisory_xact_lock(hashtextextended(:key,0))"),
                {"key": "citong:account-governance:" + self.settings.auth_schema},
            )
        accounts, subjects, _ = self.lock_accounts(
            connection, [session["account_id"], *extra_accounts]
        )
        session = (
            connection.execute(
                text(f"SELECT * FROM {self.ns}.auth_sessions WHERE token_digest=:token FOR UPDATE"),
                {"token": hashed},
            )
            .mappings()
            .one_or_none()
        )
        account = accounts.get(session["account_id"]) if session else None
        grant = None
        if admin and account:
            grant = connection.execute(
                text(
                    f"SELECT id FROM {self.ns}.platform_role_grants WHERE account_id=:account "
                    "AND revoked_at IS NULL AND role_code='PLATFORM_ADMIN' ORDER BY id FOR SHARE"
                ),
                {"account": account["id"]},
            ).first()
        # now()/CURRENT_TIMESTAMP would be stale after a lock wait.
        now = connection.execute(text("SELECT clock_timestamp()")).scalar_one()
        if (
            not session
            or not account
            or account["status"] != "active"
            or subjects[account["actor_subject_id"]]["status"] != "active"
            or session["revoked_at"] is not None
            or session["security_version"] != account["security_version"]
            or now >= session["idle_expires_at"]
            or now >= session["absolute_expires_at"]
        ):
            raise AuthError("AUTH_SESSION_INVALID")
        if admin and grant is None:
            raise AuthError("AUTH_FORBIDDEN", 403)
        if recent and now >= session["created_at"] + timedelta(
            seconds=self.settings.auth_recent_seconds
        ):
            raise AuthError("AUTH_REAUTH_REQUIRED", 401)
        connection.execute(
            text(
                f"UPDATE {self.ns}.auth_sessions SET last_seen_at=:now,"
                "idle_expires_at=LEAST(absolute_expires_at,:now+:idle*interval '1 second') WHERE id=:id"
            ),
            {"id": session["id"], "now": now, "idle": self.settings.auth_idle_seconds},
        )
        return Identity(
            account["id"],
            account["actor_subject_id"],
            account["display_name"],
            account["security_version"],
            session["id"],
            session["created_at"],
            session["absolute_expires_at"],
        )

    def recheck_locked_identity(self, connection, identity, *, recent=False):
        """Revalidate the already-held identity AFTER downstream lock waits.

        Call only in the same transaction as locked_identity. This acquires no
        later-to-earlier locks and does not extend the idle deadline a second time.
        """
        row = (
            connection.execute(
                text(
                    f"SELECT s.*,a.status AS account_status,a.security_version AS current_security,"
                    f"p.status AS subject_status FROM {self.ns}.auth_sessions s "
                    f"JOIN {self.ns}.accounts a ON a.id=s.account_id "
                    f"JOIN {self.ns}.actor_subjects p ON p.id=a.actor_subject_id "
                    "WHERE s.id=:session AND s.account_id=:account"
                ),
                {"session": identity.session_id, "account": identity.account_id},
            )
            .mappings()
            .one_or_none()
        )
        now = connection.execute(text("SELECT clock_timestamp()")).scalar_one()
        if (
            row is None
            or row["account_status"] != "active"
            or row["subject_status"] != "active"
            or row["revoked_at"] is not None
            or row["security_version"] != row["current_security"]
            or now >= row["idle_expires_at"]
            or now >= row["absolute_expires_at"]
        ):
            raise AuthError("AUTH_SESSION_INVALID")
        if recent and now >= row["created_at"] + timedelta(
            seconds=self.settings.auth_recent_seconds
        ):
            raise AuthError("AUTH_REAUTH_REQUIRED", 401)
        return now

    def login(self, handle, password, peer, request_id, old_token=None):
        self.throttle(handle, peer)
        with self.transaction() as connection:
            before = (
                connection.execute(
                    text(
                        f"SELECT a.id,a.security_version,c.password_hash,c.credential_version "
                        f"FROM {self.ns}.accounts a LEFT JOIN {self.ns}.account_credentials c "
                        "ON c.account_id=a.id WHERE a.login_handle=:handle"
                    ),
                    {"handle": handle},
                )
                .mappings()
                .one_or_none()
            )
        encoded = before["password_hash"] if before and before["password_hash"] else self.dummy_hash
        valid = verify_password(encoded, password)
        if not valid or not before or not before["password_hash"]:
            with self.transaction() as connection:
                self.event(connection, "login_rejected", request_id)
            raise AuthError("AUTH_INVALID_CREDENTIALS")
        token = secrets.token_urlsafe(32)
        rehash = HASHER.hash(password) if HASHER.check_needs_rehash(encoded) else None
        with self.transaction() as connection:
            old = None
            if isinstance(old_token, str) and TOKEN.fullmatch(old_token):
                old = connection.execute(
                    text(
                        f"SELECT account_id FROM {self.ns}.auth_sessions WHERE token_digest=:token"
                    ),
                    {"token": digest_token(old_token)},
                ).scalar_one_or_none()
            accounts, subjects, credentials = self.lock_accounts(
                connection, [before["id"], *([old] if old else [])]
            )
            account = accounts.get(before["id"])
            credential = credentials.get(before["id"])
            if (
                not account
                or not credential
                or account["status"] != "active"
                or subjects[account["actor_subject_id"]]["status"] != "active"
                or account["security_version"] != before["security_version"]
                or credential["credential_version"] != before["credential_version"]
                or credential["password_hash"] != encoded
            ):
                raise AuthError("AUTH_INVALID_CREDENTIALS")
            if old:
                connection.execute(
                    text(
                        f"UPDATE {self.ns}.auth_sessions SET revoked_at=clock_timestamp(),revoke_reason='relogin' "
                        "WHERE token_digest=:token AND revoked_at IS NULL"
                    ),
                    {"token": digest_token(old_token)},
                )
            if rehash:
                connection.execute(
                    text(
                        f"UPDATE {self.ns}.account_credentials SET password_hash=:hash WHERE account_id=:id"
                    ),
                    {"hash": rehash, "id": account["id"]},
                )
            now = connection.execute(text("SELECT clock_timestamp()")).scalar_one()
            connection.execute(
                text(
                    f"INSERT INTO {self.ns}.auth_sessions "
                    "(account_id,token_digest,security_version,created_at,last_seen_at,idle_expires_at,absolute_expires_at) "
                    "VALUES (:account,:token,:version,:now,:now,:idle,:absolute)"
                ),
                {
                    "account": account["id"],
                    "token": digest_token(token),
                    "version": account["security_version"],
                    "now": now,
                    "idle": now + timedelta(seconds=self.settings.auth_idle_seconds),
                    "absolute": now + timedelta(seconds=self.settings.auth_absolute_seconds),
                },
            )
            self.event(connection, "login_success", request_id, actor=account["id"])
            result = {
                "id": str(account["id"]),
                "actor_subject_id": str(account["actor_subject_id"]),
                "display_name": account["display_name"],
            }
        return token, {"account": result, "csrf_token": self.csrf(token)}

    def session(self, token):
        with self.transaction() as connection:
            identity = self.locked_identity(connection, token)
        return {
            "account": identity.public(),
            "csrf_token": self.csrf(token),
            "absolute_expires_at": identity.absolute_expires_at.isoformat(),
        }

    def logout(self, token, request_id):
        with self.transaction() as connection:
            identity = self.locked_identity(connection, token)
            connection.execute(
                text(
                    f"UPDATE {self.ns}.auth_sessions SET revoked_at=clock_timestamp(),revoke_reason='logout' WHERE id=:id"
                ),
                {"id": identity.session_id},
            )
            self.event(connection, "logout", request_id, actor=identity.account_id)

    def revoke(self, connection, account_id, reason):
        version = connection.execute(
            text(
                f"UPDATE {self.ns}.accounts SET security_version=security_version+1 WHERE id=:id RETURNING security_version"
            ),
            {"id": account_id},
        ).scalar_one()
        connection.execute(
            text(
                f"UPDATE {self.ns}.auth_sessions SET revoked_at=clock_timestamp(),revoke_reason=:reason WHERE account_id=:id AND revoked_at IS NULL"
            ),
            {"id": account_id, "reason": reason},
        )
        return version

    def password(self, token, current_password, new_password, peer, request_id):
        validate_new_password(new_password)
        with self.transaction() as connection:
            identity = self.locked_identity(connection, token, recent=True)
            before = (
                connection.execute(
                    text(f"SELECT * FROM {self.ns}.account_credentials WHERE account_id=:id"),
                    {"id": identity.account_id},
                )
                .mappings()
                .one()
            )
        self.throttle("password:" + str(identity.account_id), peer)
        if not verify_password(before["password_hash"], current_password):
            raise AuthError("AUTH_INVALID_CREDENTIALS")
        encoded = HASHER.hash(new_password)
        with self.transaction() as connection:
            identity = self.locked_identity(connection, token, recent=True)
            credential = connection.execute(
                text(
                    f"SELECT credential_version FROM {self.ns}.account_credentials WHERE account_id=:id"
                ),
                {"id": identity.account_id},
            ).scalar_one()
            if credential != before["credential_version"]:
                raise AuthError("AUTH_SESSION_INVALID")
            connection.execute(
                text(
                    f"UPDATE {self.ns}.account_credentials SET password_hash=:hash,credential_version=credential_version+1,password_changed_at=clock_timestamp() WHERE account_id=:id"
                ),
                {"id": identity.account_id, "hash": encoded},
            )
            self.revoke(connection, identity.account_id, "password_change")
            self.event(connection, "password_change", request_id, actor=identity.account_id)

    def manage(self, token, target, expected, reason, request_id, *, status=None):
        with self.transaction() as connection:
            identity = self.locked_identity(
                connection, token, extra_accounts=(target,), admin=True, recent=True
            )
            account = (
                connection.execute(
                    text(f"SELECT status,security_version FROM {self.ns}.accounts WHERE id=:id"),
                    {"id": target},
                )
                .mappings()
                .one_or_none()
            )
            if account is None:
                raise AuthError("ACCOUNT_NOT_FOUND", 404)
            if account["security_version"] != expected:
                raise AuthError("ACCOUNT_VERSION_CONFLICT", 409)
            if status == "disabled":
                if identity.account_id == target:
                    raise AuthError("ACCOUNT_SELF_DISABLE_REJECTED", 409)
                others = connection.execute(
                    text(
                        f"SELECT count(*) FROM {self.ns}.platform_role_grants g "
                        f"JOIN {self.ns}.accounts a ON a.id=g.account_id "
                        f"JOIN {self.ns}.actor_subjects s ON s.id=a.actor_subject_id "
                        "WHERE g.revoked_at IS NULL AND g.role_code='PLATFORM_ADMIN' "
                        "AND a.status='active' AND s.status='active' AND a.id<>:target"
                    ),
                    {"target": target},
                ).scalar_one()
                if not others:
                    raise AuthError("ACCOUNT_LAST_ADMIN_REJECTED", 409)
            event = "account_status" if status else "admin_revoke"
            version = account["security_version"]
            if status and status != account["status"]:
                # The T030 trigger requires status/version to change together.
                connection.execute(
                    text(
                        f"UPDATE {self.ns}.accounts SET status=:status,security_version=security_version+1 WHERE id=:id"
                    ),
                    {"id": target, "status": status},
                )
                version += 1
                connection.execute(
                    text(
                        f"UPDATE {self.ns}.auth_sessions SET revoked_at=clock_timestamp(),revoke_reason='account_status' WHERE account_id=:id AND revoked_at IS NULL"
                    ),
                    {"id": target},
                )
            elif not status:
                version = self.revoke(connection, target, "admin_revoke")
            self.event(
                connection,
                event,
                request_id,
                actor=identity.account_id,
                target=target,
                details={
                    "previous_status": account["status"],
                    "status": status or account["status"],
                    "previous_version": account["security_version"],
                    "version": version,
                    "reason": reason,
                },
            )
            return {
                "id": str(target),
                "status": status or account["status"],
                "security_version": version,
            }

    def set_credential(self, account_id, password):
        """Offline operator capability, never exposed as a public password-reset API."""
        validate_new_password(password)
        encoded = HASHER.hash(password)
        with self.transaction() as connection:
            accounts, _, _ = self.lock_accounts(connection, [account_id])
            if account_id not in accounts:
                raise AuthError("ACCOUNT_NOT_FOUND", 404)
            connection.execute(
                text(
                    f"INSERT INTO {self.ns}.account_credentials AS credential (account_id,password_hash) VALUES (:id,:hash) "
                    "ON CONFLICT(account_id) DO UPDATE SET password_hash=EXCLUDED.password_hash,"
                    "credential_version=credential.credential_version+1,password_changed_at=clock_timestamp()"
                ),
                {"id": account_id, "hash": encoded},
            )
            self.revoke(connection, account_id, "credential_reset")
            self.event(connection, "credential_reset", uuid4(), target=account_id)

    def prune(self):
        """Delete expired budgets/sessions only, retaining separate security events."""
        with self.transaction() as connection:
            buckets = connection.execute(
                text(
                    f"DELETE FROM {self.ns}.auth_rate_buckets WHERE expires_at < clock_timestamp()-interval '1 day'"
                )
            )
            sessions = connection.execute(
                text(
                    f"DELETE FROM {self.ns}.auth_sessions WHERE absolute_expires_at < clock_timestamp()-interval '1 day'"
                )
            )
            return {"expired_buckets": buckets.rowcount, "expired_sessions": sessions.rowcount}
