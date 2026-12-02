"""ASGI app; local safe entry is `python -m citong.api`.

Direct Uvicorn deployment must explicitly use backend/logging.json,
--no-access-log and --no-proxy-headers; deployment policies belong to T105.
"""

from contextlib import asynccontextmanager

from fastapi import FastAPI

from citong.api.audit import router as audit_router
from citong.api.authentication import install_authentication
from citong.api.health import router as health_router
from citong.api.openapi import configure_openapi
from citong.api.projects import router as projects_router
from citong.api.storage import install_storage
from citong.api.tracing import TraceBoundary
from citong.modules.authorization.service import Authorization
from citong.modules.identity.authentication import Authentication
from citong.settings import Settings


@asynccontextmanager
async def lifespan(application: FastAPI):
    settings = getattr(application.state, "settings", None) or Settings()
    application.state.settings = settings
    application.state.authentication = Authentication(settings) if settings.auth_enabled else None
    application.state.authorization = (
        Authorization(application.state.authentication) if settings.auth_enabled else None
    )
    try:
        yield
    finally:
        if application.state.authentication:
            application.state.authentication.engine.dispose()


def create_app(settings: Settings | None = None) -> FastAPI:
    application = FastAPI(
        title="刺桐智护 API", version="0.2.0", openapi_url="/api/openapi.json", lifespan=lifespan
    )
    application.include_router(health_router, prefix="/api")
    if settings is not None:
        application.state.settings = settings
    install_authentication(application)
    application.include_router(projects_router, prefix="/api")
    application.include_router(audit_router, prefix="/api")
    # The transport is installed, but real capture/evidence adapters and durable
    # service configuration are explicit server integration (T047). Missing
    # services return a closed 503; no SIM adapter is available through settings.
    install_storage(application)
    application.add_middleware(TraceBoundary)
    configure_openapi(application)
    return application


app = create_app()
