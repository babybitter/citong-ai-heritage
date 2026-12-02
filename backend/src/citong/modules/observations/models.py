"""Immutable inputs. Evidence remains unbound until T033 validates a real snapshot."""

from dataclasses import dataclass
from datetime import datetime
from uuid import UUID


@dataclass(frozen=True)
class Author:
    account_id: UUID
    membership_id: UUID
    authorization_version: int


@dataclass(frozen=True)
class AssetReference:
    asset_id: UUID
    version: int
    kind: str


@dataclass(frozen=True)
class ObservationInput:
    asset: AssetReference
    description: str
    limitations: str
    source_kind: str
    source_reference: str
    observed_at: datetime | None = None
    time_certainty: str = "unknown"


@dataclass(frozen=True)
class TargetCondition:
    code: str
    title: str
    asset: AssetReference
    candidate_ids: tuple[UUID, ...]
    scope_basis: str


class VersionConflict(Exception):
    """Refresh current state; never silently overwrite a competing change."""
