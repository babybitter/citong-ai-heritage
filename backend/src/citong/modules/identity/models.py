"""Typed permission records; PostgreSQL revision 0003 owns structural constraints.

Role bindings are inputs to authorization, never proof of appointment or permission
to sign a professional decision. Authentication credentials belong to T035.
"""

from dataclasses import dataclass
from enum import StrEnum
from uuid import UUID


class ProjectRole(StrEnum):
    PROJECT_MANAGER = "PROJECT_MANAGER"
    INSPECTOR = "INSPECTOR"
    EXPERT = "EXPERT"
    KNOWLEDGE_MANAGER = "KNOWLEDGE_MANAGER"
    VIEWER = "VIEWER"


class MembershipStatus(StrEnum):
    ACTIVE = "active"
    SUSPENDED = "suspended"
    REVOKED = "revoked"


class ExplicitAction(StrEnum):
    AUDIT_READ = "audit.read"
    CAPTURE_EXECUTE = "capture.execute"
    EVIDENCE_DOWNLOAD = "evidence.download"
    EVIDENCE_EXPORT = "evidence.export"
    ASSET_MAINTAIN = "asset.maintain"
    SOP_DRAFT = "sop.draft"
    SOP_PUBLISH = "sop.publish"
    KNOWLEDGE_PUBLISH = "knowledge.publish"
    REPORT_DRAFT = "report.draft"
    REPORT_PUBLISH = "report.publish"


@dataclass(frozen=True)
class AuthorizationSnapshot:
    project_id: UUID
    membership_id: UUID
    account_id: UUID
    version: int
    status: MembershipStatus
    role_codes: tuple[ProjectRole, ...]
    explicit_actions: tuple[ExplicitAction, ...]
    policy_version: str = "T005-v1"


@dataclass(frozen=True)
class ActiveRoleBinding:
    project_id: UUID
    membership_id: UUID
    account_id: UUID
    actor_subject_id: UUID
    subject_kind: str
    identity_state: str
    authorization_version: int
    role_code: ProjectRole
    explicit_actions: tuple[ExplicitAction, ...]
    policy_version: str


class AuthorizationVersionConflict(Exception):
    """The current version changed; refresh instead of overwriting another decision."""
