"""Opt-in local browser fixture. Never imported by production app or migrations.

Run with CITONG_TEST_ENV_FILE pointing to the explicit native test configuration.
Only the schema created by auth_db is cleaned up on orderly shutdown. Runtime
credentials are written to the ignored .runtime folder, never standard output.
"""

import json
from contextlib import contextmanager
from pathlib import Path

import uvicorn
from test_authentication import auth_db
from test_authorization import permissions_db

from citong.main import create_app
from citong.settings import Settings


def main():
    destination = Path(__file__).resolve().parents[2] / ".runtime" / "t036-browser-fixture.json"
    destination.parent.mkdir(parents=True, exist_ok=True)
    with contextmanager(auth_db.__wrapped__)() as db:
        permissions_db.__wrapped__(db)
        values = db["settings"].model_dump()
        values["auth_public_origin"] = "http://127.0.0.1:5174"
        settings = Settings(_env_file=None, **values)
        destination.write_text(
            json.dumps(
                {
                    "purpose": "SIM isolated local browser QA only; no real qualification",
                    "schema": db["schema"],
                    "api_url": "http://127.0.0.1:8002",
                    "origin": settings.auth_public_origin,
                    "password": db["password"],
                    "accounts": {
                        "sim_user": "EXPERT in SIM-PROJECT-a; VIEWER in SIM-PROJECT-b",
                        "sim_admin": "PROJECT_MANAGER in SIM-PROJECT-a; platform fixture admin",
                        "sim_other": "no project memberships; platform fixture admin",
                    },
                    "ids": {key: str(value) for key, value in db["ids"].items()},
                    "projects": {
                        "a": str(db["project_a"]),
                        "b": str(db["project_b"]),
                    },
                    "memberships": {
                        f"{key[0]}:{key[1]}": str(value) for key, value in db["members"].items()
                    },
                },
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )
        print("SIM browser fixture ready; credentials stored only under .runtime")
        uvicorn.run(
            create_app(settings),
            host="127.0.0.1",
            port=8002,
            proxy_headers=False,
            access_log=False,
            log_level="warning",
        )


if __name__ == "__main__":
    main()
