"""Offline credential reset and expired-session cleanup; no passwords in arguments."""

import argparse
import getpass
import json
from pathlib import Path
from uuid import UUID

from citong.modules.identity.authentication import Authentication
from citong.settings import Settings


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["reset-password", "prune"])
    parser.add_argument("--env-file", required=True, type=Path)
    parser.add_argument("--account-id", type=UUID)
    args = parser.parse_args()
    instance = None
    try:
        settings = Settings(_env_file=args.env_file)
        if not settings.auth_enabled:
            raise ValueError("authentication_must_be_configured")
        instance = Authentication(settings)
        if args.action == "reset-password":
            if not args.account_id:
                raise ValueError("account_id_required")
            password = getpass.getpass("New password (hidden): ")
            repeated = getpass.getpass("Repeat new password (hidden): ")
            if password != repeated:
                raise ValueError("password_confirmation_mismatch")
            instance.set_credential(args.account_id, password)
            result = {"status": "credential_reset_all_sessions_revoked"}
        else:
            result = instance.prune()
        print(json.dumps(result))
        return 0
    except Exception as exc:  # noqa: BLE001 -- operator output must never serialize credential-bearing exceptions
        print(json.dumps({"status": "failed", "error_type": type(exc).__name__}))
        return 1
    finally:
        if instance:
            instance.engine.dispose()


if __name__ == "__main__":
    raise SystemExit(main())
