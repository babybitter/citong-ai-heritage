import argparse
import json
from pathlib import Path

from alembic.config import Config
from alembic.script import ScriptDirectory
from citong.infrastructure.database import database_engine, validate_schema
from citong.infrastructure.health import dependency_health
from citong.settings import Settings
from citong.worker.runner import check_worker_readiness
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

ROOT = Path(__file__).resolve().parents[1]


def preflight(settings):
    validate_schema(settings, settings.auth_schema)
    config = Config()
    config.set_main_option("script_location", str(ROOT / "backend/migrations"))
    expected = ScriptDirectory.from_config(config).get_heads()
    dependencies = dependency_health(settings)
    actual = []
    if dependencies["database"]["status"] == "ready":
        engine = database_engine(settings)
        try:
            with engine.connect() as c:
                c.execute(text("SET TRANSACTION READ ONLY"))
                actual = sorted(
                    c.scalars(
                        text(f'SELECT version_num FROM "{settings.auth_schema}".alembic_version')
                    ).all()
                )
        except SQLAlchemyError:
            actual = []
        finally:
            engine.dispose()
    worker = check_worker_readiness(settings)
    flags = {
        "authentication": settings.auth_enabled,
        "https_cookie": settings.auth_secure_cookie,
        "video": settings.video_extension_enabled,
        "visual_research": settings.vision_research_enabled,
        "custom_spatial_source": settings.spatial_directory is not None,
    }
    ok = (
        all(v["status"] == "ready" for v in dependencies.values())
        and worker["job_processing_ready"]
        and bool(expected)
        and sorted(expected) == actual
    )
    return {
        "environment": settings.app_env,
        "infrastructure_ready": ok,
        "expected_revisions": expected,
        "current_revision": actual[0] if len(actual) == 1 else None,
        "current_revisions": actual,
        "dependencies": dependencies,
        "worker_ready": worker["job_processing_ready"],
        "flags": flags,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description='Read-only deployment readiness. Prints only capability flags and diagnostic codes.')
    parser.add_argument("--env-file", type=Path, required=True)
    parser.add_argument("--require-production", action="store_true")
    args = parser.parse_args()
    try:
        s = Settings(_env_file=args.env_file)
        if args.require_production and s.app_env != "production":
            raise ValueError("wrong environment")
        result = preflight(s)
    except (ValueError, OSError, SQLAlchemyError) as exc:
        result = {"infrastructure_ready": False, "configuration_error": type(exc).__name__}
    print(json.dumps(result, ensure_ascii=False))
    raise SystemExit(0 if result["infrastructure_ready"] else 1)
