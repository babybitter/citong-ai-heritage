"""Immutable asset revision records; they do not grant access or field approval."""

from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from uuid import UUID


class AssetKind(StrEnum):
    SITE = "site"
    BUILDING = "building"
    COMPONENT = "component"
    POINT = "point"


class AssetStatus(StrEnum):
    DRAFT = "draft"
    ACTIVE = "active"
    INACTIVE = "inactive"
    ARCHIVED = "archived"


@dataclass(frozen=True)
class AssetRevision:
    project_id: UUID
    asset_id: UUID
    version: int
    code: str
    place_id: UUID | None
    kind: AssetKind
    name: str
    status: AssetStatus
    parent_id: UUID | None
    parent_version: int | None
    parent_kind: AssetKind | None
    location_description: str | None
    location_verification: str
    recapture_requirements: str | None
    source_kind: str
    source_reference: str
    changed_by_account_id: UUID
    changed_by_membership_id: UUID
    changed_by_authorization_version: int
    changed_by_authorization_status: str
    reason: str
    changed_at: datetime
