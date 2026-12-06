from datetime import date
from typing import Annotated, Literal
from uuid import UUID

from pydantic import Field, JsonValue, model_validator

from citong.api.contracts import ResponseModel, UtcTimestamp, VersionString
from citong.modules.assets.commands import Command


class BatchReview(Command):
    review_id: UUID
    review_version: VersionString


class CreateReportBatch(Command):
    template: Literal["daily", "periodic"]
    start_date: date
    end_date_exclusive: date
    reviews: Annotated[list[BatchReview], Field(min_length=1, max_length=30)]

    @model_validator(mode="after")
    def range_and_sources(self):
        days = (self.end_date_exclusive - self.start_date).days
        if (
            not 1 <= days <= 31
            or (self.template == "daily" and days != 1)
            or len({r.review_id for r in self.reviews}) != len(self.reviews)
        ):
            raise ValueError("REPORT_PERIOD_OR_SOURCE_INVALID")
        return self


class RetryReportBatch(Command):
    ordinals: Annotated[
        list[Annotated[int, Field(strict=True, ge=1, le=30)]], Field(min_length=1, max_length=30)
    ]


class ReportBatchSummary(ResponseModel):
    batch_id: UUID
    template: Literal["daily", "periodic"]
    window_start: UtcTimestamp
    window_end: UtcTimestamp
    created_at: UtcTimestamp
    metrics_digest: str


class PeriodicItem(ResponseModel):
    ordinal: int
    review_id: UUID
    review_version: VersionString
    state: Literal["pending", "succeeded", "failed"]
    error_code: str | None
    report_id: UUID | None
    report_version: VersionString | None


class PeriodicSnapshot(ResponseModel):
    batch_id: UUID
    template: Literal["daily", "periodic"]
    time_zone: Literal["Asia/Shanghai"]
    metrics_digest: str
    statistics: dict[str, JsonValue]


class ReportBatch(ReportBatchSummary):
    statistics: dict[str, JsonValue]
    items: list[PeriodicItem]


class ReportBatchList(ResponseModel):
    items: list[ReportBatchSummary]
    next_cursor: str | None
