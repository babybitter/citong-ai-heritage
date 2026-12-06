from typing import Annotated, Literal
from uuid import UUID

from pydantic import Field, model_validator

from citong.api.contracts import ResponseModel, UtcTimestamp, VersionString
from citong.modules.assets.commands import Command, Name, Note

Unit = Annotated[float, Field(strict=True, ge=0, le=1, allow_inf_nan=False)]


class Rectangle(Command):
    type: Literal["rect"]
    coordinates: tuple[Unit, Unit, Unit, Unit]

    @model_validator(mode="after")
    def nonempty(self):
        left, top, right, bottom = self.coordinates
        if left >= right or top >= bottom:
            raise ValueError("nonempty_rectangle_required")
        return self


class Polygon(Command):
    type: Literal["polygon"]
    coordinates: Annotated[list[tuple[Unit, Unit]], Field(min_length=3, max_length=256)]


Geometry = Annotated[Rectangle | Polygon, Field(discriminator="type")]


class SaveReviewAnnotation(Command):
    working_image_id: UUID
    coordinate_space_id: UUID
    source_snapshot_id: UUID
    annotation_id: UUID | None = None
    expected_version: VersionString | None = None
    geometry: Geometry
    label: Name
    reason: Note

    @model_validator(mode="after")
    def version_reference(self):
        if (self.annotation_id is None) != (self.expected_version is None):
            raise ValueError("annotation_and_version_required_together")
        return self


class AnnotationImage(ResponseModel):
    original_file_id: UUID
    capture_id: UUID
    file_id: UUID
    coordinate_space_id: UUID
    sha256: str = Field(pattern="^[a-f0-9]{64}$")
    width: int = Field(gt=0)
    height: int = Field(gt=0)
    raw_width: int = Field(gt=0)
    raw_height: int = Field(gt=0)
    orientation: int = Field(ge=1, le=8)


class PublishedAnnotation(ResponseModel):
    annotation_id: UUID
    version: VersionString
    annotation_version_id: UUID
    snapshot_id: UUID
    manifest_sha256: str = Field(pattern="^[a-f0-9]{64}$")
    coordinate_space_id: UUID
    working_image_id: UUID
    geometry: Geometry
    origin_kind: Literal["human", "model"]
    label: str
    reason: str
    author_account_id: UUID
    created_at: UtcTimestamp


class ReviewAnnotationPage(ResponseModel):
    source_snapshot_id: UUID
    image: AnnotationImage
    items: list[PublishedAnnotation] = Field(max_length=100)
    next_cursor: str | None
