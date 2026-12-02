"""Explicit controls for the currently owned SIM browser fixture, never real users."""

import argparse
import json
import os
from pathlib import Path
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from citong.infrastructure.database import TEST_SCHEMA, database_engine
from citong.modules.identity.models import MembershipStatus, ProjectRole
from citong.modules.identity.repository import persist_authorization_change
from citong.settings import Settings


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "action", choices=("revoke-project-b", "restore-project-b", "expire-sessions")
    )
    action = parser.parse_args().action
    path = Path(__file__).resolve().parents[2] / ".runtime" / "t036-browser-fixture.json"
    fixture = json.loads(path.read_text(encoding="utf-8"))
    settings = Settings(_env_file=os.environ["CITONG_TEST_ENV_FILE"])
    schema = fixture["schema"]
    if settings.app_env != "test" or not TEST_SCHEMA.fullmatch(schema):
        raise ValueError("explicit_owned_test_fixture_required")
    engine = database_engine(settings)
    try:
        with engine.begin() as c:
            user = UUID(fixture["ids"]["user"])
            handle = c.execute(
                text(f'SELECT login_handle FROM "{schema}".accounts WHERE id=:id'), {"id": user}
            ).scalar_one()
            if handle != "sim_user":
                raise ValueError("fixture_identity_mismatch")
            if action == "expire-sessions":
                count = c.execute(
                    text(
                        f"UPDATE \"{schema}\".auth_sessions SET revoked_at=clock_timestamp(),revoke_reason='admin_revoke' WHERE account_id=:id AND revoked_at IS NULL"
                    ),
                    {"id": user},
                ).rowcount
                print(json.dumps({"action": action, "affected_sessions": count}))
            else:
                member = UUID(fixture["memberships"]["user:project_b"])
                row = c.execute(
                    text(
                        f'SELECT authorization_version,status FROM "{schema}".project_memberships WHERE id=:id AND account_id=:account FOR UPDATE'
                    ),
                    {"id": member, "account": user},
                ).one()
                restore = action == "restore-project-b"
                version = persist_authorization_change(
                    c,
                    schema=schema,
                    project_id=UUID(fixture["projects"]["b"]),
                    membership_id=member,
                    expected_version=row.authorization_version,
                    status=MembershipStatus.ACTIVE if restore else MembershipStatus.REVOKED,
                    role_codes=(ProjectRole.VIEWER,) if restore else (),
                    explicit_actions=(),
                    changed_by_account_id=UUID(fixture["ids"]["admin"]),
                    reason="SIM browser QA " + action,
                ).version
                print(json.dumps({"action": action, "authorization_version": version}))
    finally:
        engine.dispose()


if __name__ == "__main__":
    try:
        main()
    except SQLAlchemyError:
        raise SystemExit("SIM_CONTROL_FAILED: database operation rolled back") from None
