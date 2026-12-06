from dataclasses import dataclass
from datetime import datetime
from typing import Protocol
from uuid import UUID


@dataclass(frozen=True)
class ReturnProposal:
    project_id: UUID
    execution_id: UUID
    submitted_version: int
    submitted_items: tuple[tuple[UUID, UUID, int, UUID, str], ...]
    author_actor_ids: tuple[UUID, ...]


@dataclass(frozen=True)
class ReturnRecord:
    proposal: ReturnProposal
    request_record_id: UUID
    request_record_version: int
    review_assignment_id: UUID
    expert_account_id: UUID
    expert_actor_id: UUID
    professional_scope: str
    source_reference: str
    missing_items: tuple[str, ...]
    authority_reason: str
    valid_from: datetime
    valid_until: datetime
    revoked: bool = False


class ReturnReader(Protocol):
    def identity_accounts(
        self, connection, project_id: UUID, execution_id: UUID
    ) -> tuple[UUID, ...]: ...

    def current(
        self, connection, proposal: ReturnProposal, now: datetime
    ) -> ReturnRecord | None: ...
