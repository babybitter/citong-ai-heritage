from typing import Literal
from uuid import UUID

from pydantic import Field

from citong.api.contracts import ErrorCode, ResponseModel, UtcTimestamp, VersionString
from citong.modules.assets.commands import Kind, Status


class AssetResponse(ResponseModel):
    project_id: UUID
    asset_id: UUID
    version: VersionString
    code: str
    kind: Kind
    place_id: UUID | None
    name: str
    status: Status
    parent_id: UUID | None
    parent_version: VersionString | None
    parent_kind: Kind | None
    location_description: str | None
    location_verification: Literal["unknown", "draft", "confirmed"]
    recapture_requirements: str | None
    source_kind: Literal["user_provided", "design_fixture", "field_verified"]
    source_reference: str
    changed_by_account_id: UUID
    changed_by_membership_id: UUID
    changed_by_authorization_version: VersionString
    changed_by_authorization_status: Literal["active"]
    reason: str
    changed_at: UtcTimestamp


class AssetPageResponse(ResponseModel):
    items: list[AssetResponse] = Field(max_length=100)
    next_cursor: str | None = Field(max_length=128)
    evaluated_at: UtcTimestamp
    can_maintain: bool


class AssetCommandResponse(ResponseModel):
    operation_id: UUID
    state: Literal["succeeded"]
    result: AssetResponse


class AssetRowError(ResponseModel):
    code: ErrorCode
    fields: list[str] = Field(max_length=20)


class AssetImportRowResponse(ResponseModel):
    row_number: int = Field(strict=True, ge=1, le=1000000)
    result: AssetResponse | None
    error: AssetRowError | None


class AssetImportResponse(ResponseModel):
    operation_id: UUID
    state: Literal["succeeded"]
    rows: list[AssetImportRowResponse] = Field(min_length=1, max_length=100)
    succeeded_count: int = Field(strict=True, ge=0, le=100)
    failed_count: int = Field(strict=True, ge=0, le=100)
