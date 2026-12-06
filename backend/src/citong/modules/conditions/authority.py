from dataclasses import asdict, dataclass
from datetime import datetime
from typing import Protocol
from uuid import UUID

from sqlalchemy import text

from citong.modules.authorization.models import ResourceFacts, ResourceRef
from citong.modules.identity.authentication import AuthError
from citong.modules.inspections.repository import row


@dataclass(frozen=True)
class DecisionRecord:
    proposal_fingerprint: str
    project_id: UUID
    component_id: UUID
    command_kind: str
    decision_id: UUID
    decision_version: int
    expert_account_id: UUID
    expert_actor_id: UUID
    review_assignment_id: UUID
    professional_scope: str
    source_reference: str
    authority_reason: str
    valid_from: datetime
    valid_until: datetime
    revoked: bool = False


class ConditionDecisionReader(Protocol):
    def identity_accounts(
        self, connection, project_id: UUID, component_id: UUID
    ) -> tuple[UUID, ...]: ...

    def current(self, connection, proposal: dict, now: datetime) -> DecisionRecord | None: ...


def current_authority(service, connection, proposal, *, verified_fingerprint, locked_accounts):
    if service.authority_reader is None:
        raise AuthError("CONDITION_AUTHORITY_UNAVAILABLE", 503)
    if (
        verified_fingerprint != proposal["fingerprint"]
        or proposal.get("evidence_ready") is not True
        or not proposal.get("observations")
        or not proposal.get("objects")
    ):
        raise AuthError("CONDITION_EVIDENCE_UNAVAILABLE", 409)
    now = connection.execute(text("SELECT clock_timestamp()")).scalar_one()
    record = service.authority_reader.current(connection, proposal, now)
    now = connection.execute(text("SELECT clock_timestamp()")).scalar_one()
    project, component = UUID(proposal["project_id"]), UUID(proposal["component_id"])
    try:
        valid = (
            isinstance(record, DecisionRecord)
            and not record.revoked
            and record.proposal_fingerprint == proposal["fingerprint"]
            and record.project_id == project
            and record.component_id == component
            and record.command_kind == proposal["command_kind"]
            and type(record.decision_version) is int
            and 0 < record.decision_version <= 9223372036854775807
            and all(
                isinstance(getattr(record, name), UUID)
                for name in (
                    "decision_id",
                    "expert_account_id",
                    "expert_actor_id",
                    "review_assignment_id",
                )
            )
            and record.expert_account_id
            in service.authority_reader.identity_accounts(connection, project, component)
            and record.expert_account_id in locked_accounts
            and str(record.expert_actor_id) not in proposal["author_actor_ids"]
            and all(
                isinstance(getattr(record, name), str)
                and 0 < len(getattr(record, name).strip())
                and len(getattr(record, name)) <= maximum
                for name, maximum in (
                    ("professional_scope", 128),
                    ("source_reference", 256),
                    ("authority_reason", 2000),
                )
            )
            and record.valid_from.tzinfo is not None
            and record.valid_until.tzinfo is not None
            and record.valid_from <= now < record.valid_until
        )
    except (TypeError, AttributeError):
        valid = False
    if not valid:
        raise AuthError("CONDITION_AUTHORITY_INVALID", 409)
    auth = service.authorization
    principal = auth._principal(connection, record.expert_account_id)
    if principal.actor_subject_id != record.expert_actor_id:
        raise AuthError("CONDITION_AUTHORITY_INVALID", 409)
    context = auth._project(connection, principal, project)
    inputs = auth._lock_inputs(connection, principal, context)
    inputs = (
        inputs[0],
        inputs[1],
        [
            grant
            for grant in inputs[2]
            if grant["kind"] != "assignment" or grant["id"] == record.review_assignment_id
        ],
    )
    authors = frozenset(UUID(a) for a in proposal["author_actor_ids"])
    facts = ResourceFacts(
        ResourceRef("condition_scope", component),
        project,
        int(proposal["component_version"]),
        frozenset({"review.decide"}),
        "metadata",
        professional_scope=record.professional_scope,
        authors_complete=bool(authors),
        evidence_ready=True,
        collectors=authors,
        submitters=authors,
    )
    decision = auth._evaluate(
        principal,
        context,
        facts,
        "review.decide",
        inputs,
        connection.execute(text("SELECT clock_timestamp()")).scalar_one(),
    )
    grant = row(
        connection,
        f"SELECT * FROM {service.ns}.resource_authorizations WHERE project_id=:p AND id=:id FOR SHARE",
        {"p": project, "id": record.review_assignment_id},
    )
    if (
        not grant
        or grant["id"] not in decision.input_record_ids
        or grant["kind"] != "assignment"
        or grant["resource_type"] != "condition_scope"
        or grant["resource_id"] != component
        or grant["account_id"] != record.expert_account_id
    ):
        raise AuthError("CONDITION_AUTHORITY_INVALID", 409)
    return record


def record_json(record):
    return {
        key: str(value)
        if isinstance(value, UUID) or key == "decision_version"
        else value.isoformat()
        if isinstance(value, datetime)
        else value
        for key, value in asdict(record).items()
    }
