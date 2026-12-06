from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request

from citong.api.annotation_contracts import (
    PublishedAnnotation,
    ReviewAnnotationPage,
    SaveReviewAnnotation,
)
from citong.api.assets import key, query
from citong.api.authentication import register_request_body, request_body, token
from citong.api.contracts import VersionString, error_responses
from citong.api.reviews import service
from citong.modules.evidence.measurement import ConfirmMeasurement, Measurement, RecordedMeasurement
from citong.modules.identity.authentication import AuthError
from citong.modules.reviews import annotations, measurements

router = APIRouter(tags=["reviews"])
BASE = (
    "/projects/{project_id}/reviews/{review_id}/versions/{review_version}/observations/"
    "{observation_id}/versions/{observation_version}/files/{file_id}/annotations"
)
ERRORS = error_responses(401, 403, 404, 409, 413, 415, 422, 500, 503)


def scope(
    request: Request,
    project_id: UUID,
    review_id: UUID,
    review_version: VersionString,
    observation_id: UUID,
    observation_version: VersionString,
    file_id: UUID,
):
    return (
        token(request),
        project_id,
        review_id,
        int(review_version),
        observation_id,
        int(observation_version),
        file_id,
    )


Scope = Annotated[tuple, Depends(scope)]
Axis = Annotated[float, Query(ge=0, le=1, allow_inf_nan=False)]


@router.get(
    BASE.removesuffix("/annotations") + "/measurement", response_model=Measurement, responses=ERRORS
)
def image_measurement(
    request: Request,
    target: Scope,
    working_file_id: UUID,
    coordinate_space_id: UUID,
    x1: Axis,
    y1: Axis,
    x2: Axis,
    y2: Axis,
):
    query(request, {"working_file_id", "coordinate_space_id", "x1", "y1", "x2", "y2"})
    if (x1, y1) == (x2, y2):
        raise AuthError("REQUEST_VALIDATION_FAILED", 422)
    reviews = service(request)
    with annotations.context(reviews, *target) as (conn, _, _, params, image, _role):
        if (
            image["file_id"] != working_file_id
            or image["coordinate_space_id"] != coordinate_space_id
        ):
            raise AuthError("RESOURCE_VERSION_CONFLICT", 409)
        return measurements.evaluate(
            reviews,
            conn,
            params,
            image,
            (x1, y1),
            (x2, y2),
            request.app.state.settings.calibration_directory,
        )


MEASUREMENT = BASE.removesuffix("/annotations") + "/measurement"


@router.post(
    MEASUREMENT,
    response_model=RecordedMeasurement,
    status_code=201,
    responses=ERRORS,
    openapi_extra={"x-body-budget-bytes": 4096},
)
@request_body(max_bytes=4096)
def confirm_measurement(request: Request, target: Scope, body: ConfirmMeasurement):
    query(request, set())
    return measurements.save(
        service(request),
        target,
        body,
        key(request),
        request.app.state.settings.calibration_directory,
    )


@router.get(BASE, response_model=ReviewAnnotationPage, responses=ERRORS)
def list_annotations(
    request: Request,
    target: Scope,
    limit: int = Query(50, ge=1, le=100),
    cursor: str | None = Query(None, min_length=1, max_length=256),
):
    query(request, {"limit", "cursor"}, limit)
    return annotations.read(service(request), target, limit=limit, cursor=cursor)


@router.get(
    BASE + "/{annotation_id}/versions/{annotation_version}",
    response_model=PublishedAnnotation,
    responses=ERRORS,
)
def annotation_revision(
    request: Request, target: Scope, annotation_id: UUID, annotation_version: VersionString
):
    query(request, set())
    return annotations.read(
        service(request), target, annotation=annotation_id, version=int(annotation_version)
    )


@router.post(
    BASE,
    response_model=PublishedAnnotation,
    status_code=201,
    responses=ERRORS,
    openapi_extra={"x-body-budget-bytes": 32768},
)
@request_body(max_bytes=32768)
def save_annotation(request: Request, target: Scope, body: SaveReviewAnnotation):
    query(request, set())
    return annotations.save(service(request), target, body, key(request))


def install_annotations(application):
    application.include_router(router, prefix="/api")
    register_request_body(application, "POST", "/api" + BASE, save_annotation)
    register_request_body(application, "POST", "/api" + MEASUREMENT, confirm_measurement)
