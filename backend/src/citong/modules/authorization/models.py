from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from typing import Protocol
from uuid import UUID

from sqlalchemy.engine import Connection


@dataclass(frozen=True)
class ResourceRef:
    kind: str
    id: UUID


@dataclass(frozen=True)
class ResourceFacts:
    ref: ResourceRef
    project_id: UUID
    version: int
    allowed_actions: frozenset[str] = frozenset()
    classification: str = "restricted"
    professional_scope: str | None = None
    authors_complete: bool = False
    evidence_ready: bool = False
    review_ready: bool = False
    professional_required: bool = True
    collectors: frozenset[UUID] = frozenset()
    submitters: frozenset[UUID] = frozenset()
    authors: frozenset[UUID] = frozenset()
    reviewers: frozenset[UUID] = frozenset()
    executors: frozenset[UUID] = frozenset()
    assignment_grant_id: UUID | None = None


class ResourceAdapter(Protocol):
    def resolve(
        self, connection: Connection, resource_id: UUID, *, lock: bool
    ) -> ResourceFacts | None: ...

    def list_ids(self, connection: Connection, project_id: UUID) -> list[UUID]: ...


@dataclass(frozen=True)
class Principal:
    account_id: UUID
    actor_subject_id: UUID
    subject_kind: str
    identity_state: str


@dataclass(frozen=True)
class ProjectContext:
    id: UUID
    name: str
    membership_id: UUID
    authorization_version: int
    roles: frozenset[str]
    explicit_actions: frozenset[str]
    policy_version: str


@dataclass(frozen=True)
class AuthorizedResource:
    resource: ResourceFacts
    action: str
    project: ProjectContext
    principal: Principal
    evaluated_at: datetime
    input_record_ids: tuple[UUID, ...] = field(default_factory=tuple)


@dataclass(frozen=True)
class AuditReadScope:
    project: ProjectContext
    principal: Principal
    own_subject_id: UUID | None
    evaluated_at: datetime
    input_record_ids: tuple[UUID, ...]
    policy_version: str = "T039-audit-v1"


@dataclass(frozen=True)
class CommandScope:
    project_id: UUID
    account_id: UUID
    actor_subject_id: UUID
    action: str
    target: ResourceRef


@dataclass(frozen=True)
class CommandLookup:
    scope: CommandScope
    authority_refs: tuple[ResourceRef, ...]
    operation_id: UUID | None
    state: str


@dataclass(frozen=True)
class AuthorizedCommand:
    lookup: CommandLookup
    decisions: tuple[AuthorizedResource, ...]
    recheck: Callable[[], tuple[AuthorizedResource, ...]] = field(repr=False, compare=False)
    locked_accounts: frozenset[UUID] = frozenset()


class CommandPolicy(Protocol):
    action: str

    def lock_scope_and_lookup(
        self, connection: Connection, scope: CommandScope, request: object
    ) -> CommandLookup: ...

    def check_result_visibility(
        self,
        connection: Connection,
        lookup: CommandLookup,
        decisions: tuple[AuthorizedResource, ...],
    ) -> None: ...


@dataclass(frozen=True)
class Rule:
    roles: frozenset[str]
    purpose: str | None = None
    assignment: bool = False
    access_scope: bool = False
    professional: bool = False
    require_evidence: bool = False
    require_review: bool = False
    exclude: tuple[str, ...] = ()
    explicit_by_role: tuple[tuple[str, str], ...] = ()


def rule(roles: str, **kwargs) -> Rule:
    names = {
        "M": "PROJECT_MANAGER",
        "I": "INSPECTOR",
        "E": "EXPERT",
        "K": "KNOWLEDGE_MANAGER",
        "V": "VIEWER",
    }
    return Rule(frozenset(names[role] for role in roles), **kwargs)
