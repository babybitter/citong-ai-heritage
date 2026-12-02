"""T034 executable design contracts, NOT an authorization or persistence engine.

Condition names describe facts that future SERVER adapters must establish under
T036 locks. Never deserialize a ContractContext from HTTP or accept a boolean as
proof of permission. Every result is explicitly engineering-contract-only.
"""

from dataclasses import asdict, dataclass
from types import MappingProxyType
from uuid import UUID

CONTRACT_VERSION = "T034-v3"
CONTRACT_SCOPE = "engineering_contract_only"


class ContractViolation(ValueError):
    """A fixed contract code; no request body or secret-bearing values."""


class VersionConflict(ContractViolation):
    pass


def positive(value):
    return type(value) is int and value > 0


@dataclass(frozen=True)
class ExactReference:
    project_id: UUID
    kind: str
    id: UUID
    version: int | None = None
    sha256: str | None = None
    resolution: str = "contract_fixture"

    def __post_init__(self):
        versioned = {
            "observation",
            "condition",
            "condition_link",
            "decision",
            "knowledge",
            "template",
            "model",
            "configuration",
            "sop_instance",
        }
        immutable = {
            "candidate",
            "evidence_snapshot",
            "file",
            "capture",
            "annotation_version",
            "coordinate_space",
        }
        if not isinstance(self.project_id, UUID) or not isinstance(self.id, UUID):
            raise ContractViolation("REFERENCE_ID_INVALID")
        if self.kind not in versioned | immutable:
            raise ContractViolation("REFERENCE_KIND_UNSUPPORTED")
        if (self.kind in versioned and not positive(self.version)) or (
            self.kind in immutable and self.version is not None
        ):
            raise ContractViolation("REFERENCE_VERSION_INVALID")
        if self.sha256 is not None and (
            len(self.sha256) != 64 or any(c not in "0123456789abcdef" for c in self.sha256)
        ):
            raise ContractViolation("REFERENCE_HASH_INVALID")
        if self.kind == "evidence_snapshot" and self.sha256 is None:
            raise ContractViolation("EVIDENCE_MANIFEST_REQUIRED")
        if self.resolution not in {"contract_fixture", "t032_reader", "t033_reader"}:
            raise ContractViolation("REFERENCE_RESOLUTION_UNSUPPORTED")
        if self.resolution == "t032_reader" and self.kind not in {
            "observation",
            "candidate",
            "condition",
            "condition_link",
        }:
            raise ContractViolation("REFERENCE_RESOLVER_MISMATCH")
        if self.resolution == "t033_reader" and self.kind not in {
            "evidence_snapshot",
            "file",
            "capture",
            "annotation_version",
            "coordinate_space",
        }:
            raise ContractViolation("REFERENCE_RESOLVER_MISMATCH")


@dataclass(frozen=True)
class StateToken:
    project_id: UUID
    object_kind: str
    object_id: UUID
    state: str
    version: int

    def __post_init__(self):
        if (
            not isinstance(self.project_id, UUID)
            or not isinstance(self.object_id, UUID)
            or not positive(self.version)
        ):
            raise ContractViolation("STATE_ID_OR_VERSION_INVALID")


@dataclass(frozen=True)
class StateCommand:
    project_id: UUID
    object_kind: str
    object_id: UUID
    transition_id: str
    expected_version: int
    reason: str


@dataclass(frozen=True)
class ContractContext:
    """SIM/design witness inputs only, not a real T036 allow receipt."""

    satisfied: frozenset[str]
    references: tuple[ExactReference, ...] = ()
    scope: str = CONTRACT_SCOPE


@dataclass(frozen=True)
class Transition:
    object_kind: str
    id: str
    sources: tuple[str, ...]
    target: str
    authority: str
    guard_action: str | None
    conditions: tuple[str, ...]
    required_references: tuple[str, ...]
    transactional_effects: tuple[str, ...]
    asynchronous_effects: tuple[str, ...]
    implementation_owner: str


BASE_CONDITIONS = ("current_identity_and_membership", "current_action_scope_and_purpose")
PROFESSIONAL = (
    "current_qualification_and_appointment",
    "current_assignment",
    "stable_actor_independent",
    "authors_complete",
)


def _t(
    kind,
    name,
    sources,
    target,
    authority,
    action,
    conditions=(),
    refs=(),
    owner="",
    effects=(),
    asynchronous=(),
):
    return Transition(
        kind,
        name,
        tuple(sources.split()),
        target,
        authority,
        action,
        BASE_CONDITIONS + tuple(conditions),
        tuple(refs),
        (
            "append_transition_event",
            "compare_and_increment_expected_version",
            "append_minimal_audit",
        )
        + tuple(effects),
        tuple(asynchronous),
        owner,
    )


# Per-object rules. None is deliberate: T036 currently has no such action;
# future handlers must register one, never replace it with a broad generic allow.
TRANSITIONS = (
    _t(
        "inspection",
        "inspection.submit",
        "draft",
        "submitted",
        "assigned I; M/E with capture.execute",
        "observation.submit",
        ("current_assignment", "required_capture_complete", "storage_confirmed", "evidence_bound"),
        ("observation", "evidence_snapshot"),
        "T047/T048/T049",
        ("freeze_submission_refs",),
        ("request_review_dispatch",),
    ),
    _t(
        "inspection",
        "inspection.route_review",
        "submitted",
        "awaiting_review",
        "M or limited dispatch service",
        None,
        ("assignment_recorded",),
        ("observation", "evidence_snapshot"),
        "T047/T055",
    ),
    _t(
        "inspection",
        "inspection.request_evidence",
        "awaiting_review",
        "needs_supplement",
        "assigned independent E",
        "review.evidence.request",
        PROFESSIONAL + ("missing_items_recorded",),
        ("observation",),
        "T055",
        ("preserve_prior_submission",),
    ),
    _t(
        "inspection",
        "inspection.supplement",
        "needs_supplement",
        "submitted",
        "assigned I; M/E with capture.execute",
        "observation.supplement",
        ("current_assignment", "required_capture_complete", "storage_confirmed", "evidence_bound"),
        ("observation", "evidence_snapshot"),
        "T048/T049",
        ("append_observation_version", "invalidate_old_review_binding"),
    ),
    _t(
        "inspection",
        "inspection.complete",
        "awaiting_review",
        "completed",
        "server projection of a valid independent decision",
        None,
        ("professional_decision_current", "unresolved_requirements_absent"),
        ("observation", "evidence_snapshot", "decision"),
        "T055/T065",
    ),
    _t(
        "inspection",
        "inspection.cancel",
        "draft submitted awaiting_review needs_supplement",
        "cancelled",
        "M",
        None,
        ("cancellation_scope_recorded",),
        (),
        "T047",
        ("retain_uncovered_plan_denominator",),
    ),
    _t(
        "analysis",
        "analysis.start",
        "queued",
        "running",
        "limited worker and current initiator",
        None,
        ("lease_current", "fencing_current", "current_initiator_authority"),
        ("evidence_snapshot",),
        "T050/T077",
    ),
    _t(
        "analysis",
        "analysis.wait_human",
        "running",
        "waiting_human",
        "limited worker",
        None,
        ("checkpoint_saved",),
        ("evidence_snapshot",),
        "T081/T088",
    ),
    _t(
        "analysis",
        "analysis.resume",
        "waiting_human",
        "queued",
        "authorized human; no professional approval implied",
        None,
        ("human_resume_recorded", "checkpoint_current"),
        ("evidence_snapshot",),
        "T081/T088",
        ("schedule_new_attempt",),
    ),
    _t(
        "analysis",
        "analysis.succeed",
        "running",
        "succeeded",
        "limited worker and current initiator",
        None,
        ("lease_current", "fencing_current", "output_registered", "current_initiator_authority"),
        ("evidence_snapshot", "model"),
        "T050/T077",
        ("append_model_output_only",),
    ),
    _t(
        "analysis",
        "analysis.fail",
        "queued running",
        "failed",
        "limited worker",
        None,
        ("failure_recorded", "fencing_current"),
        (),
        "T050",
        ("keep_manual_work_available",),
    ),
    _t(
        "analysis",
        "analysis.retry",
        "failed",
        "queued",
        "authorized requester",
        "analysis.request",
        ("current_assignment", "retry_policy_allows", "attempt_version_new"),
        ("evidence_snapshot",),
        "T050",
        ("append_attempt",),
    ),
    _t(
        "analysis",
        "analysis.cancel",
        "queued running waiting_human",
        "cancelled",
        "authorized requester/coordinator",
        None,
        ("cancel_generation_advanced",),
        (),
        "T050",
    ),
    _t(
        "condition_professional",
        "condition.confirm",
        "pending_verification",
        "confirmed",
        "independent E decision projection",
        "review.decide",
        PROFESSIONAL + ("professional_decision_current", "evidence_bound"),
        ("condition", "evidence_snapshot", "decision"),
        "T053/T055",
    ),
    _t(
        "condition_professional",
        "condition.monitor",
        "confirmed awaiting_recheck",
        "monitoring",
        "independent E",
        "review.decide",
        PROFESSIONAL + ("professional_decision_current",),
        ("condition", "decision", "evidence_snapshot"),
        "T053/T060",
    ),
    _t(
        "condition_professional",
        "condition.request_action",
        "confirmed monitoring",
        "action_required",
        "M executing an existing E decision",
        None,
        ("professional_decision_current", "action_scope_recorded"),
        ("condition", "decision"),
        "T053/T058",
        (),
        ("create_followup_once",),
    ),
    _t(
        "condition_professional",
        "condition.await_recheck",
        "action_required monitoring",
        "awaiting_recheck",
        "server projection of submitted followup feedback",
        None,
        ("feedback_submitted", "evidence_bound"),
        ("condition", "evidence_snapshot"),
        "T058/T059",
    ),
    _t(
        "condition_professional",
        "condition.archive",
        "confirmed monitoring awaiting_recheck",
        "archived",
        "M after independent E review",
        None,
        (
            "feedback_submitted",
            "professional_acceptance_current",
            "administrative_closure_current",
            "all_required_followups_satisfied",
        ),
        ("condition", "evidence_snapshot", "decision"),
        "T054/T060",
        ("retain_historical_condition_identity",),
    ),
    _t(
        "condition_professional",
        "condition.reopen",
        "archived",
        "pending_verification",
        "M arranging a new review round",
        None,
        ("reopen_reason_and_assignment",),
        ("condition",),
        "T054",
        ("append_new_review_round",),
    ),
    _t(
        "review",
        "review.assign",
        "unassigned",
        "assigned",
        "M",
        None,
        ("assignee_scope_and_independence_checked",),
        ("observation", "evidence_snapshot"),
        "T055",
    ),
    _t(
        "review",
        "review.accept",
        "assigned",
        "in_review",
        "assigned independent E",
        "review.accept",
        PROFESSIONAL,
        ("observation", "evidence_snapshot"),
        "T055",
    ),
    _t(
        "review",
        "review.return",
        "in_review",
        "needs_evidence",
        "assigned independent E",
        "review.evidence.request",
        PROFESSIONAL + ("missing_items_recorded",),
        ("observation",),
        "T055",
    ),
    _t(
        "review",
        "review.reassign_after_evidence",
        "needs_evidence disputed",
        "assigned",
        "M",
        None,
        ("new_submission_version", "assignee_scope_and_independence_checked"),
        ("observation", "evidence_snapshot"),
        "T055",
        ("invalidate_old_review_binding",),
    ),
    *tuple(
        _t(
            "review",
            "review." + outcome,
            "in_review",
            outcome,
            "assigned independent E",
            "review.decide",
            PROFESSIONAL + ("evidence_bound", "professional_decision_current"),
            ("observation", "evidence_snapshot", "decision"),
            "T055/T056",
            ("append_decision_preserve_model_output",),
        )
        for outcome in ("confirmed", "corrected", "false_positive")
    ),
    _t(
        "review",
        "review.dispute",
        "confirmed corrected false_positive",
        "disputed",
        "M/I/E within allowed scope",
        None,
        ("dispute_recorded",),
        ("decision",),
        "T055",
        ("retain_original_decision", "request_independent_second_opinion"),
    ),
    _t(
        "followup",
        "followup.start",
        "unclaimed",
        "in_progress",
        "assigned executor",
        None,
        ("current_assignment",),
        (),
        "T058",
    ),
    _t(
        "followup",
        "followup.feedback",
        "in_progress",
        "feedback_submitted",
        "assigned executor",
        "followup.feedback",
        ("current_assignment", "feedback_submitted", "storage_confirmed", "evidence_bound"),
        ("evidence_snapshot",),
        "T059",
        ("freeze_feedback_version",),
    ),
    _t(
        "followup",
        "followup.route_acceptance",
        "feedback_submitted",
        "awaiting_acceptance",
        "M arranging independent acceptance",
        None,
        ("acceptance_assignee_independent",),
        ("evidence_snapshot",),
        "T058/T060",
    ),
    _t(
        "followup",
        "followup.accept_professional",
        "awaiting_acceptance",
        "professionally_checked",
        "assigned E not feedback executor",
        "followup.close.professional",
        PROFESSIONAL
        + ("feedback_submitted", "closure_conditions_met", "professional_decision_current"),
        ("evidence_snapshot", "decision"),
        "T060",
        ("append_professional_acceptance",),
    ),
    _t(
        "followup",
        "followup.close_professional_case",
        "professionally_checked",
        "closed",
        "M not feedback executor",
        None,
        (
            "current_assignment",
            "stable_actor_independent",
            "feedback_submitted",
            "professional_acceptance_current",
            "closure_conditions_met",
        ),
        ("evidence_snapshot", "decision"),
        "T060",
        ("append_administrative_closure", "do_not_auto_archive_condition"),
    ),
    _t(
        "followup",
        "followup.close_administrative_case",
        "awaiting_acceptance",
        "closed",
        "M not feedback executor; nonprofessional only",
        "followup.close.administrative",
        (
            "current_assignment",
            "stable_actor_independent",
            "feedback_submitted",
            "professional_required_false",
            "closure_conditions_met",
        ),
        ("evidence_snapshot",),
        "T060",
        ("append_administrative_closure", "do_not_auto_archive_condition"),
    ),
    _t(
        "followup",
        "followup.return",
        "awaiting_acceptance professionally_checked",
        "in_progress",
        "appropriate independent acceptance actor",
        None,
        ("missing_items_recorded", "stable_actor_independent"),
        ("evidence_snapshot",),
        "T060",
        ("invalidate_prior_acceptance_for_new_feedback",),
    ),
    _t(
        "followup",
        "followup.cancel",
        "unclaimed in_progress feedback_submitted awaiting_acceptance",
        "cancelled",
        "M",
        None,
        ("cancellation_scope_recorded",),
        (),
        "T058",
        ("cancellation_does_not_satisfy_closure",),
    ),
    _t(
        "sop_template",
        "sop.submit",
        "draft",
        "in_review",
        "authorized M/E/I/K compiler",
        "sop.draft",
        ("template_scope_and_steps_complete",),
        ("template",),
        "T085/T086",
    ),
    _t(
        "sop_template",
        "sop.approve",
        "in_review",
        "reviewed",
        "independent E",
        "sop.review",
        PROFESSIONAL + ("professional_decision_current",),
        ("template", "decision"),
        "T086",
    ),
    _t(
        "sop_template",
        "sop.return",
        "in_review",
        "draft",
        "independent E",
        None,
        PROFESSIONAL + ("missing_items_recorded",),
        ("template",),
        "T086",
    ),
    _t(
        "sop_template",
        "sop.publish",
        "reviewed",
        "published",
        "M with explicit sop.publish",
        "sop.publish",
        ("review_content_digest_current", "professional_decision_current"),
        ("template", "decision"),
        "T085/T086",
        ("freeze_template_version", "existing_instances_keep_bound_version"),
    ),
    _t(
        "sop_template",
        "sop.disable",
        "published",
        "disabled",
        "M",
        None,
        ("disable_impact_recorded",),
        ("template",),
        "T085/T096",
        ("append_disable_event_preserve_content",),
    ),
    _t(
        "sop_instance",
        "sop_instance.start",
        "not_started",
        "running",
        "assigned executor",
        None,
        ("current_assignment", "published_template_bound"),
        ("template", "sop_instance"),
        "T087",
    ),
    _t(
        "sop_instance",
        "sop_instance.wait_expert",
        "running",
        "waiting_expert",
        "workflow projection; no automated signature",
        None,
        ("professional_step_pending",),
        ("template", "sop_instance", "evidence_snapshot"),
        "T087/T088",
    ),
    _t(
        "sop_instance",
        "sop_instance.expert_resume",
        "waiting_expert",
        "running",
        "assigned independent E",
        None,
        PROFESSIONAL + ("professional_decision_current", "evidence_bound"),
        ("template", "sop_instance", "decision", "evidence_snapshot"),
        "T088",
        ("append_step_decision_once",),
    ),
    _t(
        "sop_instance",
        "sop_instance.block",
        "running waiting_expert",
        "blocked",
        "workflow projection",
        None,
        ("blocking_reason_recorded", "checkpoint_saved"),
        ("template", "sop_instance"),
        "T087/T089",
    ),
    _t(
        "sop_instance",
        "sop_instance.resume_work",
        "blocked paused",
        "running",
        "authorized coordinator",
        None,
        ("blockers_resolved", "pending_professional_gates_absent", "checkpoint_current"),
        ("template", "sop_instance"),
        "T089",
    ),
    _t(
        "sop_instance",
        "sop_instance.resume_wait",
        "blocked paused",
        "waiting_expert",
        "authorized coordinator",
        None,
        ("blockers_resolved", "professional_step_pending", "checkpoint_current"),
        ("template", "sop_instance", "evidence_snapshot"),
        "T089",
    ),
    _t(
        "sop_instance",
        "sop_instance.pause",
        "running waiting_expert",
        "paused",
        "authorized coordinator",
        None,
        ("checkpoint_saved",),
        ("template", "sop_instance"),
        "T089",
    ),
    _t(
        "sop_instance",
        "sop_instance.complete",
        "running",
        "completed",
        "projection of all required steps",
        None,
        (
            "required_steps_complete",
            "professional_steps_satisfied",
            "pending_professional_gates_absent",
        ),
        ("template", "sop_instance", "evidence_snapshot"),
        "T087/T090",
        ("completion_not_report_publication",),
    ),
    _t(
        "sop_instance",
        "sop_instance.cancel",
        "not_started running waiting_expert paused blocked",
        "cancelled",
        "M",
        None,
        ("cancellation_scope_recorded",),
        ("template", "sop_instance"),
        "T089",
        ("retain_checkpoint_and_signed_steps",),
    ),
    _t(
        "report",
        "report.submit",
        "draft",
        "in_review",
        "authorized M/I/E compiler",
        "report.draft",
        ("report_content_complete", "evidence_bound"),
        ("evidence_snapshot", "decision"),
        "T061",
        ("freeze_review_input_digest",),
    ),
    _t(
        "report",
        "report.approve",
        "in_review",
        "reviewed",
        "assigned E distinct from authors/collectors/submitters",
        "report.review",
        PROFESSIONAL + ("review_content_digest_current", "all_professional_disputes_resolved"),
        ("evidence_snapshot", "decision"),
        "T061",
        ("append_review_binding",),
    ),
    _t(
        "report",
        "report.return",
        "in_review",
        "draft",
        "assigned independent E",
        None,
        PROFESSIONAL + ("missing_items_recorded",),
        ("evidence_snapshot",),
        "T061",
        ("invalidate_review_binding",),
    ),
    _t(
        "report",
        "report.edit_reviewed",
        "reviewed",
        "draft",
        "authorized compiler",
        "report.draft",
        ("content_revision_new",),
        ("evidence_snapshot",),
        "T061",
        ("invalidate_review_binding",),
    ),
    _t(
        "report",
        "report.publish",
        "reviewed",
        "published",
        "M or E with report.publish; not reviewer",
        "report.publish",
        (
            "stable_actor_independent",
            "review_content_digest_current",
            "evidence_and_decision_heads_current",
            "all_professional_disputes_resolved",
            "audience_and_distribution_allowed",
        ),
        ("evidence_snapshot", "decision"),
        "T061/T062",
        ("freeze_published_bytes_and_exact_refs",),
        ("render_and_notify_by_publication_id_once",),
    ),
    _t(
        "report",
        "report.void",
        "published",
        "voided",
        "authorized M/E publisher; dedicated void guard required",
        None,
        ("void_impact_and_reason_recorded",),
        ("evidence_snapshot", "decision"),
        "T061/T062",
        ("append_void_event_do_not_modify_published_payload",),
    ),
)

BY_ID = MappingProxyType({item.id: item for item in TRANSITIONS})


@dataclass(frozen=True)
class TransitionProposal:
    before: StateToken
    after: StateToken
    transition_id: str
    guard_action: str | None
    scope: str = CONTRACT_SCOPE


def evaluate_contract(current: StateToken, command: StateCommand, context: ContractContext):
    """Validate a design witness; never authorize, enqueue or mutate anything."""
    if (
        context.scope != CONTRACT_SCOPE
        or not isinstance(context.satisfied, frozenset)
        or not isinstance(context.references, tuple)
        or not all(isinstance(x, ExactReference) for x in context.references)
    ):
        raise ContractViolation("CONTRACT_SCOPE_INVALID")
    if (command.project_id, command.object_kind, command.object_id) != (
        current.project_id,
        current.object_kind,
        current.object_id,
    ):
        raise ContractViolation("COMMAND_SCOPE_MISMATCH")
    if not positive(command.expected_version) or command.expected_version != current.version:
        raise VersionConflict("EXPECTED_VERSION_CONFLICT")
    if not isinstance(command.reason, str) or not command.reason.strip():
        raise ContractViolation("REASON_REQUIRED")
    transition = BY_ID.get(command.transition_id)
    if (
        transition is None
        or transition.object_kind != current.object_kind
        or current.state not in transition.sources
    ):
        raise ContractViolation("TRANSITION_NOT_ALLOWED")
    if not set(transition.conditions).issubset(context.satisfied):
        raise ContractViolation("PRECONDITION_MISSING")
    if any(ref.project_id != current.project_id for ref in context.references):
        raise ContractViolation("CROSS_PROJECT_REFERENCE")
    identities = [(ref.kind, ref.id, ref.version) for ref in context.references]
    if len(identities) != len(set(identities)):
        raise ContractViolation("DUPLICATE_REFERENCE")
    if not set(transition.required_references).issubset({ref.kind for ref in context.references}):
        raise ContractViolation("EXACT_REFERENCE_MISSING")
    return TransitionProposal(
        current,
        StateToken(
            current.project_id,
            current.object_kind,
            current.object_id,
            transition.target,
            current.version + 1,
        ),
        transition.id,
        transition.guard_action,
    )


def verify_compare_and_swap(current: StateToken, proposal: TransitionProposal):
    """Pure CAS example; callers must implement real transactional locking in T037+."""
    if current != proposal.before:
        raise VersionConflict("EXPECTED_VERSION_CONFLICT")
    rule = BY_ID.get(proposal.transition_id)
    if (
        proposal.scope != CONTRACT_SCOPE
        or rule is None
        or rule.object_kind != current.object_kind
        or current.state not in rule.sources
        or proposal.after
        != StateToken(
            current.project_id,
            current.object_kind,
            current.object_id,
            rule.target,
            current.version + 1,
        )
    ):
        raise ContractViolation("PROPOSAL_SHAPE_INVALID")
    return proposal.after


def matrix_document():
    return {
        "contract_version": CONTRACT_VERSION,
        "scope": CONTRACT_SCOPE,
        "production_handlers_registered": False,
        "current_authorization": "T036 resources; no ContractContext accepted from request bodies",
        "transitions": [asdict(item) for item in TRANSITIONS],
        "existing_T032_tracking_state": {
            "states": ["draft", "tracking", "inactive", "archived", "superseded"],
            "meaning": "technical tracking/lineage only, not condition_professional state",
            "rules": [
                "reuse T032 revisions and merge/split events",
                "superseded only by complete restructure event",
                "archival requires T034 closure conditions in future domain service",
                "never rewrite accepted 0006 or infer expert confirmation",
            ],
        },
        "new_version_operations": [
            {
                "object_kind": kind,
                "operation": "create_revision",
                "source": "published",
                "new_state": "draft",
                "rule": "new version identity and predecessor reference; old published payload/state history remains",
            }
            for kind in ("report", "sop_template")
        ],
    }
