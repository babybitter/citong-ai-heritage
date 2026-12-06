import hashlib
from datetime import UTC, datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Query, Request
from pydantic import Field, FiniteFloat, ValidationError
from sqlalchemy import text

from citong.api.assets import query
from citong.api.assets import service as asset_service
from citong.api.authentication import request_id, token
from citong.api.contracts import ResponseModel, UtcTimestamp, VersionString, error_responses
from citong.api.spatial_references import ArchiveSpatialReference, read_reference
from citong.modules.authorization.models import ResourceRef
from citong.modules.identity.authentication import AuthError

router = APIRouter(tags=["assets"])
Label = Annotated[str, Field(min_length=1, max_length=256)]


def require_spatial(request):
    if not request.app.state.settings.spatial_extension_enabled:
        raise AuthError("RESOURCE_UNAVAILABLE", 404)


@router.get(
    "/projects/{project_id}/assets/{asset_id}/versions/{version}/spatial-reference",
    response_model=ArchiveSpatialReference,
    responses=error_responses(401, 403, 404, 422, 503),
)
def archive_reference(request: Request, project_id: UUID, asset_id: UUID, version: VersionString):
    require_spatial(request)
    query(request, set())
    asset_service(request).detail(
        token(request), project_id, asset_id, version=int(version), request_id=request_id(request)
    )
    return read_reference(
        request.app.state.settings.spatial_directory, project_id, asset_id, version
    )


class Position(ResponseModel):
    floor: Label
    frame: Label
    x_m: FiniteFloat
    y_m: FiniteFloat
    uncertainty_m: Annotated[FiniteFloat, Field(ge=0)]
    source_reference: Label


class SurveyPoint(Position):
    point_id: UUID
    point_version: VersionString


class Survey(ResponseModel):
    project_id: UUID
    authorization_reference: Label
    valid_until: UtcTimestamp
    points: list[SurveyPoint] = Field(max_length=20000)


class SpatialPoint(ResponseModel):
    point_id: UUID
    version: VersionString
    name: str
    code: str
    component_id: UUID | None
    description: str | None
    position: Position | None


class SurveyAccess(ResponseModel):
    sha256: str
    checked_at: UtcTimestamp
    valid_until: UtcTimestamp


class PointDirectory(ResponseModel):
    project_id: UUID
    evaluated_at: UtcTimestamp
    items: list[SpatialPoint]
    next_cursor: str | None
    survey: SurveyAccess | None = None


def positions(directory, project):
    if directory is None:
        return {}, None
    try:
        with (directory / f"{project}.json").open("rb") as source:
            data = source.read(4 * 1024 * 1024 + 1)
        if len(data) > 4 * 1024 * 1024:
            raise ValueError("spatial_manifest_size")
        survey = Survey.model_validate_json(data)
        if survey.project_id != project:
            raise ValueError("spatial_project_mismatch")
        checked_at = datetime.now(UTC)
        if not survey.authorization_reference.strip() or survey.valid_until <= checked_at:
            return {}, None
        indexed = {(p.point_id, p.point_version): p for p in survey.points}
        if len(indexed) != len(survey.points):
            raise ValueError("duplicate_point_revision")
        return indexed, SurveyAccess(
            sha256=hashlib.sha256(data).hexdigest(),
            checked_at=checked_at,
            valid_until=survey.valid_until,
        )
    except FileNotFoundError:
        return {}, None
    except (OSError, ValueError, ValidationError):
        raise AuthError("AUTHORIZATION_RESOURCE_UNAVAILABLE", 503) from None


@router.get(
    "/projects/{project_id}/spatial-points",
    response_model=PointDirectory,
    response_model_exclude_unset=True,
    responses=error_responses(401, 403, 404, 422, 503),
)
def spatial_points(
    request: Request,
    project_id: UUID,
    limit: int = Query(50, ge=1, le=100),
    cursor: str | None = Query(None, min_length=1, max_length=128),
    with_survey: bool = False,
):
    query(request, {"limit", "cursor", "with_survey"}, limit)
    require_spatial(request)
    assets = getattr(request.app.state, "assets", None)
    if assets is None:
        raise AuthError("AUTHORIZATION_RESOURCE_UNAVAILABLE", 503)
    page = assets.page(
        token(request),
        project_id,
        limit=limit,
        cursor=cursor,
        kind="point",
        request_id=request_id(request),
    )
    mapping, survey = positions(request.app.state.settings.spatial_directory, project_id)
    items = []
    for row in page["items"]:
        loc = mapping.get((UUID(str(row["asset_id"])), str(row["version"])))
        items.append(
            {
                "point_id": row["asset_id"],
                "version": row["version"],
                "name": row["name"],
                "code": row["code"],
                "description": row["location_description"],
                "component_id": row["parent_id"] if row["parent_kind"] == "component" else None,
                "position": loc.model_dump(include=set(Position.model_fields)) if loc else None,
            }
        )
    return {
        "project_id": project_id,
        "evaluated_at": page["evaluated_at"],
        "items": items,
        "next_cursor": page["next_cursor"],
        **({"survey": survey} if with_survey else {}),
    }


class PointObservation(ResponseModel):
    observation_id: UUID
    execution_id: UUID
    version: VersionString
    point_version: VersionString
    code: str
    description: str


class PointObservations(ResponseModel):
    project_id: UUID
    evaluated_at: UtcTimestamp
    point_id: UUID
    items: list[PointObservation]
    next_cursor: str | None


@router.get(
    "/projects/{project_id}/spatial-points/{point_id}/observations",
    response_model=PointObservations,
    responses=error_responses(401, 403, 404, 422, 503),
)
def point_observations(
    request: Request,
    project_id: UUID,
    point_id: UUID,
    cursor: str | None = Query(None, min_length=1, max_length=256),
):
    query(request, {"cursor"})
    require_spatial(request)
    service = getattr(request.app.state, "observations", None)
    if service is None:
        raise AuthError("AUTHORIZATION_RESOURCE_UNAVAILABLE", 503)
    session = token(request)
    asset = request.app.state.assets.detail(session, project_id, point_id)
    if asset["kind"] != "point":
        raise AuthError("RESOURCE_UNAVAILABLE", 404)
    auth = service.authorization
    with auth.resources(
        session, project_id, "task.read", (ResourceRef("inspection_collection", project_id),)
    ) as (db, decisions):
        actor = decisions[0].principal.account_id
        scope = UUID(
            bytes=hashlib.sha256(
                b"point-observations" + project_id.bytes + point_id.bytes + actor.bytes
            ).digest()[:16]
        )
        after = auth._decode_cursor(cursor, scope) if cursor else UUID(int=0)
        rows = db.execute(
            text(
                f"SELECT b.observation_id,b.execution_id FROM {service.ns}.observation_execution_bindings b "
                f"JOIN {service.ns}.inspection_executions e ON (e.project_id,e.id)=(b.project_id,b.execution_id) "
                f"JOIN {service.ns}.inspection_execution_versions v ON (v.project_id,v.execution_id,v.version)=(e.project_id,e.id,e.current_version) "
                "WHERE b.project_id=:project AND b.point_id=:point AND (v.assignee_account_id=:actor OR :manager) "
                "AND b.observation_id>:after ORDER BY b.observation_id LIMIT 11"
            ),
            {
                "project": project_id,
                "point": point_id,
                "actor": actor,
                "manager": "PROJECT_MANAGER" in decisions[0].project.roles,
                "after": after,
            },
        ).all()
    items = []
    for obs_id, execution_id in rows[:10]:
        obs = service.read(session, project_id, execution_id, identity=obs_id)
        items.append({field: obs[field] for field in PointObservation.model_fields})
    return {
        "project_id": project_id,
        "evaluated_at": decisions[0].evaluated_at,
        "point_id": point_id,
        "items": items,
        "next_cursor": auth._encode_cursor(rows[9].observation_id, scope)
        if len(rows) > 10
        else None,
    }
