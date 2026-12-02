"""Only registered SERVER adapters create facts; never deserialize these from request bodies."""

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


class ResourceAdapter(Protocol):
    def resolve(
        self, connection: Connection, resource_id: UUID, *, lock: bool
    ) -> ResourceFacts | None:
        """Read authoritative facts, locking current resource/ancestors when lock=True.

        A new action must lock current ancestors and validate actual relationships,
        not merely trust historical parent versions. No outbound IO in this method.
        """
        ...

    def list_ids(self, connection: Connection, project_id: UUID) -> list[UUID]:
        """Project-scoped ordered identifiers only; no content/count is returned to the caller."""
        ...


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
    """Current locked query scope; own_subject_id=None only for project managers."""

    project: ProjectContext
    principal: Principal
    own_subject_id: UUID | None
    evaluated_at: datetime
    input_record_ids: tuple[UUID, ...]
    policy_version: str = "T039-audit-v1"


@dataclass(frozen=True)
class CommandScope:
    """Scope constructed by Authorization from current identity, never HTTP facts."""

    project_id: UUID
    account_id: UUID
    actor_subject_id: UUID
    action: str
    target: ResourceRef


@dataclass(frozen=True)
class CommandLookup:
    """Private persisted-key lookup, withheld until full current permission passes."""

    scope: CommandScope
    authority_refs: tuple[ResourceRef, ...]
    operation_id: UUID | None
    state: str  # new / in_progress / succeeded / rejected / expired


@dataclass(frozen=True)
class AuthorizedCommand:
    lookup: CommandLookup
    decisions: tuple[AuthorizedResource, ...]
    recheck: Callable[[], tuple[AuthorizedResource, ...]] = field(repr=False, compare=False)


class CommandPolicy(Protocol):
    """Registered server policy. It must not emit key-specific responses in lookup.

    The policy locks a key-id-independent scope and finds existing operations;
    it does not claim or mutate business state before current authority passes.
    Authority refs identify the live capture task/context, not upload-intent CAS.
    """

    action: str

    def lock_scope_and_lookup(
        self, connection: Connection, scope: CommandScope, request: object
    ) -> CommandLookup: ...

    def check_result_visibility(
        self,
        connection: Connection,
        lookup: CommandLookup,
        decisions: tuple[AuthorizedResource, ...],
    ) -> None:
        """Read current result/relationship scope, including existing in-progress/tombstone."""
        ...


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
