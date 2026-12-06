import hashlib
import math
from datetime import datetime
from pathlib import Path
from typing import Annotated, Literal
from uuid import UUID

from pydantic import Field, FiniteFloat, ValidationError, model_validator

from citong.api.contracts import ResponseModel, UtcTimestamp
from citong.modules.assets.commands import Command

Unit = Annotated[FiniteFloat, Field(strict=True, ge=0, le=1)]
Positive = Annotated[FiniteFloat, Field(strict=True, gt=0)]
Ref = Annotated[str, Field(min_length=1, max_length=256, pattern=r".*\S.*")]
Point = tuple[Unit, Unit]


class Calibration(ResponseModel):
    calibration_id: UUID
    project_id: UUID
    original_file_id: UUID
    working_file_id: UUID
    capture_id: UUID
    coordinate_space_id: UUID
    working_sha256: Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
    method: Literal["coplanar_reference_segment"]
    authorization_ref: Ref
    error_assessment_ref: Ref
    valid_from: UtcTimestamp
    valid_until: UtcTimestamp
    view: Literal["verified_frontoparallel", "oblique", "unverified"]
    distance_m: Positive
    distance_min_m: Positive
    distance_max_m: Positive
    region: tuple[Unit, Unit, Unit, Unit]
    reference_start: Point
    reference_end: Point
    reference_length_mm: Positive
    relative_error_bound: Annotated[FiniteFloat, Field(strict=True, ge=0, lt=1)]
    endpoint_error_px: Positive

    @model_validator(mode="after")
    def coherent(self):
        x1, y1, x2, y2 = self.region
        if (
            x1 >= x2
            or y1 >= y2
            or self.reference_start == self.reference_end
            or not all(
                x1 <= x <= x2 and y1 <= y <= y2
                for x, y in (self.reference_start, self.reference_end)
            )
            or self.distance_min_m > self.distance_max_m
            or self.valid_from >= self.valid_until
        ):
            raise ValueError("invalid_planar_calibration")
        return self


class PhysicalLength(ResponseModel):
    length_mm: FiniteFloat
    error_bound_mm: FiniteFloat
    calibration_id: UUID
    calibration_sha256: str
    method: Literal["coplanar_reference_segment"]
    assessment_ref: Ref
    working_distance_m: Positive


Limit = Literal[
    "scale_missing",
    "scale_unreviewed",
    "blur_reported",
    "sharpness_unreviewed",
    "exposure_not_usable",
    "calibration_absent",
    "calibration_invalid",
    "calibration_expired",
    "image_mismatch",
    "view_not_supported",
    "distance_out_of_range",
    "outside_calibrated_region",
    "calculation_out_of_range",
]


class Measurement(ResponseModel):
    original_file_id: UUID
    working_file_id: UUID
    coordinate_space_id: UUID
    working_sha256: str
    width: int
    height: int
    start: Point
    end: Point
    length_px: FiniteFloat
    physical: PhysicalLength | None
    limitations: list[Limit]


class ConfirmMeasurement(Command):
    source_snapshot_id: UUID
    working_file_id: UUID
    coordinate_space_id: UUID
    start: Point
    end: Point
    expected_calibration_sha256: Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")] | None
    expected_limitations: Annotated[list[Limit], Field(max_length=13)]

    @model_validator(mode="after")
    def distinct_endpoints(self):
        if self.start == self.end:
            raise ValueError("distinct_endpoints_required")
        return self


class RecordedMeasurement(ResponseModel):
    id: UUID
    source_snapshot_id: UUID
    review_version: str
    author_account_id: UUID
    created_at: UtcTimestamp
    result: Measurement


def read_calibration(directory: Path | None, project, capture):
    if directory is None:
        return None, None, "calibration_absent"
    try:
        with (directory / str(project) / f"{capture}.json").open("rb") as source:
            payload = source.read(16385)
        if len(payload) > 16384:
            return None, None, "calibration_invalid"
        return Calibration.model_validate_json(payload), hashlib.sha256(payload).hexdigest(), None
    except FileNotFoundError:
        return None, None, "calibration_absent"
    except (OSError, ValidationError):
        return None, None, "calibration_invalid"


def measure(
    image, project, quality, start: Point, end: Point, now: datetime, directory: Path | None
):
    def pixels(a, b):
        return math.hypot((b[0] - a[0]) * image["width"], (b[1] - a[1]) * image["height"])

    length = pixels(start, end)
    limits = []
    if quality.get("scale") != "present":
        limits.append("scale_missing" if quality.get("scale") == "absent" else "scale_unreviewed")
    if quality.get("sharpness") != "clear":
        limits.append(
            "blur_reported" if quality.get("sharpness") == "blurred" else "sharpness_unreviewed"
        )
    if quality.get("exposure") != "usable":
        limits.append("exposure_not_usable")
    record, digest, reason = read_calibration(directory, project, image["capture_id"])
    if reason:
        limits.append(reason)
    else:
        if not (
            record.project_id == project
            and record.original_file_id == image["original_file_id"]
            and record.working_file_id == image["file_id"]
            and record.capture_id == image["capture_id"]
            and record.coordinate_space_id == image["coordinate_space_id"]
            and record.working_sha256 == image["sha256"]
        ):
            limits.append("image_mismatch")
        elif not record.valid_from <= now < record.valid_until:
            limits.append("calibration_expired")
        elif record.view != "verified_frontoparallel":
            limits.append("view_not_supported")
        elif not record.distance_min_m <= record.distance_m <= record.distance_max_m:
            limits.append("distance_out_of_range")
        else:
            x1, y1, x2, y2 = record.region
            if any(not (x1 <= x <= x2 and y1 <= y <= y2) for x, y in (start, end)):
                limits.append("outside_calibrated_region")
    physical = None
    if not limits:
        scale = record.reference_length_mm / pixels(record.reference_start, record.reference_end)
        mm = length * scale
        bound = mm * record.relative_error_bound + 2 * record.endpoint_error_px * scale * (
            1 + record.relative_error_bound
        )
        if not (math.isfinite(mm) and math.isfinite(bound) and scale > 0):
            limits.append("calculation_out_of_range")
        else:
            physical = PhysicalLength(
                length_mm=mm,
                error_bound_mm=bound,
                calibration_id=record.calibration_id,
                calibration_sha256=digest,
                method=record.method,
                assessment_ref=record.error_assessment_ref,
                working_distance_m=record.distance_m,
            )
    return Measurement(
        original_file_id=image["original_file_id"],
        working_file_id=image["file_id"],
        coordinate_space_id=image["coordinate_space_id"],
        working_sha256=image["sha256"],
        width=image["width"],
        height=image["height"],
        start=start,
        end=end,
        length_px=length,
        physical=physical,
        limitations=limits,
    )
