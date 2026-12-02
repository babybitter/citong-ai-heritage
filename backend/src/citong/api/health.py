"""Process liveness is not database or business readiness."""

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from citong.api.contracts import LivenessResponse, ReadinessResponse
from citong.infrastructure.health import dependency_health

router = APIRouter(prefix="/health", tags=["health"])


@router.get("/live", response_model=LivenessResponse)
def live() -> dict[str, str]:
    return {"status": "ok", "service": "citong-api", "stage": "foundation"}


@router.get(
    "/ready",
    response_model=ReadinessResponse,
    responses={
        503: {
            "model": ReadinessResponse,
            "description": "Infrastructure not ready; business readiness is never implied.",
        }
    },
)
def ready(request: Request) -> JSONResponse:
    dependencies = dependency_health(request.app.state.settings)
    available = all(item["status"] == "ready" for item in dependencies.values())
    return JSONResponse(
        status_code=200 if available else 503,
        content=ReadinessResponse(
            status="ready" if available else "not_ready",
            scope="infrastructure_only",
            business_ready=False,
            dependencies=dependencies,
        ).model_dump(mode="json", exclude_none=True),
    )
