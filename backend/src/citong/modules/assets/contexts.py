import hashlib
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol
from uuid import UUID

from sqlalchemy import text

from citong.modules.assets.commands import canonical
from citong.modules.authorization.models import ResourceFacts, ResourceRef
from citong.modules.identity.authentication import AuthError
from citong.modules.identity.repository import _schema


class AssetCollectionAdapter:
    def __init__(self, schema):
        self.ns = _schema(schema)

    def resolve(self, connection, resource_id, *, lock):
        row = connection.execute(
            text(
                f"SELECT id FROM {self.ns}.projects WHERE id=:id" + (" FOR SHARE" if lock else "")
            ),
            {"id": resource_id},
        ).first()
        if row is None:
            return None
        return ResourceFacts(
            ResourceRef("asset_collection", resource_id),
            resource_id,
            1,
            frozenset({"asset.read", "asset.maintain"}),
            "metadata",
            professional_required=False,
        )

    def list_ids(self, connection, project_id):
        return [project_id]


@dataclass(frozen=True)
class ActivationProposal:
    project_id: UUID
    asset_id: UUID
    version: int
    payload_sha256: str
    ancestors: tuple[tuple[UUID, int], ...]


@dataclass(frozen=True)
class ActivationConfirmation:
    proposal: ActivationProposal
    confirmation_id: UUID
    expert_subject_id: UUID
    manager_subject_id: UUID
    source_reference: str
    valid_from: datetime
    valid_until: datetime
    revoked: bool = False


class ActivationReader(Protocol):
    def current(
        self, connection, proposal: ActivationProposal, now: datetime
    ) -> ActivationConfirmation | None: ...


def proposal_for(project, asset, version, fields, ancestors):
    return ActivationProposal(
        project,
        asset,
        version,
        hashlib.sha256(canonical(fields)).hexdigest(),
        tuple((a.asset_id, a.version) for a in ancestors),
    )


def check_confirmation(reader, connection, proposal, now):
    if reader is None:
        raise AuthError("ASSET_ACTIVATION_UNAVAILABLE", 503)
    result = reader.current(connection, proposal, now)
    if (
        not isinstance(result, ActivationConfirmation)
        or result.proposal != proposal
        or result.revoked
        or not all(
            isinstance(v, UUID)
            for v in (result.confirmation_id, result.expert_subject_id, result.manager_subject_id)
        )
        or not isinstance(result.source_reference, str)
        or not result.source_reference.strip()
        or len(result.source_reference) > 256
    ):
        raise AuthError("ASSET_CONFIRMATION_INVALID", 409)
    now = connection.execute(text("SELECT clock_timestamp()")).scalar_one()
    try:
        valid = (
            result.valid_from.tzinfo is not None
            and result.valid_until.tzinfo is not None
            and result.valid_from <= now < result.valid_until
        )
    except (TypeError, AttributeError):
        valid = False
    if not valid:
        raise AuthError("ASSET_CONFIRMATION_INVALID", 409)
    return result
