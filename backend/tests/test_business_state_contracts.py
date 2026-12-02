"""T034 pure design witnesses. No real roles, signatures, transactions or queue."""

from dataclasses import FrozenInstanceError, replace
from uuid import UUID

import pytest

from citong.modules.state_contracts import (
    BY_ID,
    CONTRACT_SCOPE,
    TRANSITIONS,
    ContractContext,
    ContractViolation,
    ExactReference,
    StateCommand,
    StateToken,
    VersionConflict,
    evaluate_contract,
    matrix_document,
    verify_compare_and_swap,
)

PROJECT = UUID(int=1)
OBJECT = UUID(int=2)


def witness(transition_id, *, version=1):
    spec = BY_ID[transition_id]
    immutable = {
        "evidence_snapshot",
        "file",
        "candidate",
        "capture",
        "annotation_version",
        "coordinate_space",
    }
    refs = tuple(
        ExactReference(
            PROJECT,
            kind,
            UUID(int=20 + i),
            None if kind in immutable else 1,
            "a" * 64 if kind == "evidence_snapshot" else None,
        )
        for i, kind in enumerate(spec.required_references)
    )
    state = StateToken(PROJECT, spec.object_kind, OBJECT, spec.sources[0], version)
    command = StateCommand(
        PROJECT, spec.object_kind, OBJECT, transition_id, version, "SIM contract reason"
    )
    context = ContractContext(frozenset(spec.conditions), refs)
    return state, command, context


def test_analysis_success_does_not_complete_inspection_or_create_expert_state():
    current, command, context = witness("analysis.succeed")
    inspection = StateToken(PROJECT, "inspection", UUID(int=3), "awaiting_review", 4)
    proposal = evaluate_contract(current, command, context)
    assert proposal.after.state == "succeeded"
    assert proposal.scope == CONTRACT_SCOPE
    assert inspection.state == "awaiting_review" and inspection.version == 4
    with pytest.raises(ContractViolation, match="COMMAND_SCOPE_MISMATCH"):
        evaluate_contract(inspection, command, context)
    assert "append_model_output_only" in BY_ID[command.transition_id].transactional_effects


@pytest.mark.parametrize(
    "missing",
    [
        "current_qualification_and_appointment",
        "current_assignment",
        "stable_actor_independent",
        "authors_complete",
        "current_identity_and_membership",
        "evidence_bound",
    ],
)
def test_review_contract_requires_independent_current_qualified_evidence_inputs(missing):
    current, command, context = witness("review.confirmed")
    with pytest.raises(ContractViolation, match="PRECONDITION_MISSING"):
        evaluate_contract(
            current, command, replace(context, satisfied=context.satisfied - {missing})
        )


def test_arbitrary_snapshot_uuid_without_manifest_or_missing_reference_is_not_ready():
    with pytest.raises(ContractViolation, match="EVIDENCE_MANIFEST_REQUIRED"):
        ExactReference(PROJECT, "evidence_snapshot", OBJECT)
    current, command, context = witness("inspection.submit")
    with pytest.raises(ContractViolation, match="EXACT_REFERENCE_MISSING"):
        evaluate_contract(current, command, replace(context, references=()))


@pytest.mark.parametrize("value", [0, -1, True, 1.5, "1", None])
def test_versions_are_positive_internal_integers_not_wire_strings_or_booleans(value):
    current, command, context = witness("inspection.submit")
    with pytest.raises(VersionConflict):
        evaluate_contract(current, replace(command, expected_version=value), context)


def test_two_commands_read_same_version_second_contract_commit_conflicts():
    current, command, context = witness("inspection.submit")
    first = evaluate_contract(current, command, context)
    second = evaluate_contract(current, command, context)
    committed = verify_compare_and_swap(current, first)
    assert committed.version == 2
    with pytest.raises(VersionConflict):
        verify_compare_and_swap(committed, second)
    with pytest.raises(VersionConflict):
        evaluate_contract(committed, command, context)
    assert current.version == 1


@pytest.mark.parametrize("transition", ["followup.close_professional_case", "condition.archive"])
def test_feedback_or_professional_acceptance_cannot_be_skipped(transition):
    current, command, context = witness(transition)
    for absent in ("feedback_submitted", "professional_acceptance_current"):
        with pytest.raises(ContractViolation, match="PRECONDITION_MISSING"):
            evaluate_contract(
                current, command, replace(context, satisfied=context.satisfied - {absent})
            )


def test_manager_administrative_close_is_for_nonprofessional_scope_only():
    current, command, context = witness("followup.close_administrative_case")
    with pytest.raises(ContractViolation, match="PRECONDITION_MISSING"):
        evaluate_contract(
            current,
            command,
            replace(context, satisfied=context.satisfied - {"professional_required_false"}),
        )
    proposal = evaluate_contract(current, command, context)
    assert proposal.after.state == "closed"
    assert "do_not_auto_archive_condition" in BY_ID[command.transition_id].transactional_effects
    # Existing T036 refuses administrative close when professional_required=True.
    # T060 must register a distinct post-professional action; never flip the flag.
    assert BY_ID["followup.close_professional_case"].guard_action is None
    assert (
        BY_ID["followup.close_administrative_case"].guard_action == "followup.close.administrative"
    )


@pytest.mark.parametrize("transition_id", ["sop.return", "report.return"])
def test_missing_evidence_return_requires_dedicated_independent_guard(transition_id):
    current, command, context = witness(transition_id)
    spec = BY_ID[transition_id]
    # Current review guards demand complete evidence, so they cannot authorize
    # a missing-evidence return. Future dedicated guards must retain independence.
    assert spec.guard_action is None
    assert "evidence_bound" not in spec.conditions
    assert evaluate_contract(current, command, context).after.state == "draft"
    for absent in (
        "missing_items_recorded",
        "current_qualification_and_appointment",
        "current_assignment",
        "stable_actor_independent",
        "authors_complete",
    ):
        with pytest.raises(ContractViolation, match="PRECONDITION_MISSING"):
            evaluate_contract(
                current, command, replace(context, satisfied=context.satisfied - {absent})
            )
    assert BY_ID["sop.approve"].guard_action == "sop.review"
    assert BY_ID["report.approve"].guard_action == "report.review"


def test_analysis_retry_rechecks_current_assignment_before_new_attempt():
    current, command, context = witness("analysis.retry")
    assert BY_ID[command.transition_id].guard_action == "analysis.request"
    with pytest.raises(ContractViolation, match="PRECONDITION_MISSING"):
        evaluate_contract(
            current, command, replace(context, satisfied=context.satisfied - {"current_assignment"})
        )
    proposal = evaluate_contract(current, command, context)
    assert proposal.after.state == "queued" and proposal.after.version == current.version + 1


def test_sop_resume_cannot_jump_pending_expert_gate_and_completion_is_separate():
    current, command, context = witness("sop_instance.resume_work")
    with pytest.raises(ContractViolation):
        evaluate_contract(
            current,
            command,
            replace(context, satisfied=context.satisfied - {"pending_professional_gates_absent"}),
        )
    current, command, context = witness("sop_instance.resume_wait")
    assert evaluate_contract(current, command, context).after.state == "waiting_expert"
    assert (
        "completion_not_report_publication" in BY_ID["sop_instance.complete"].transactional_effects
    )


def test_cross_project_reference_cannot_be_silently_filtered():
    current, command, context = witness("review.confirmed")
    cross_project = replace(context.references[0], project_id=UUID(int=99))
    with pytest.raises(ContractViolation, match="CROSS_PROJECT_REFERENCE"):
        evaluate_contract(
            current, command, replace(context, references=(cross_project,) + context.references[1:])
        )


def test_unknown_jump_blank_reason_and_production_scope_fail_closed():
    current, command, context = witness("inspection.submit")
    for changed in [
        replace(command, transition_id="inspection.auto_expert_confirm"),
        replace(command, reason=" "),
    ]:
        with pytest.raises(ContractViolation):
            evaluate_contract(current, changed, context)
    with pytest.raises(ContractViolation, match="CONTRACT_SCOPE_INVALID"):
        evaluate_contract(current, command, replace(context, scope="production"))
    with pytest.raises(FrozenInstanceError):
        current.state = "completed"


def test_published_versions_cannot_become_drafts_by_state_transition():
    current, command, context = witness("report.submit")
    with pytest.raises(ContractViolation, match="TRANSITION_NOT_ALLOWED"):
        evaluate_contract(replace(current, state="published"), command, context)
    assert all(t.target != "draft" for t in TRANSITIONS if "published" in t.sources)
    assert {x["object_kind"] for x in matrix_document()["new_version_operations"]} == {
        "report",
        "sop_template",
    }


def test_catalog_is_finite_per_object_and_retains_future_guard_gaps():
    assert len(BY_ID) == len(TRANSITIONS)
    assert {t.object_kind for t in TRANSITIONS} == {
        "inspection",
        "analysis",
        "condition_professional",
        "review",
        "followup",
        "sop_template",
        "sop_instance",
        "report",
    }
    assert BY_ID["report.publish"].guard_action == "report.publish"
    assert BY_ID["report.void"].guard_action is None
    assert matrix_document()["production_handlers_registered"] is False
    assert "tracking" in matrix_document()["existing_T032_tracking_state"]["states"]


@pytest.mark.parametrize(
    "transition_id",
    [
        "inspection.submit",
        "review.corrected",
        "condition.monitor",
        "followup.accept_professional",
        "sop.publish",
        "report.publish",
    ],
)
def test_declared_happy_path_is_only_an_immutable_contract_proposal(transition_id):
    current, command, context = witness(transition_id)
    result = evaluate_contract(current, command, context)
    assert result.before == current and result.after.version == current.version + 1
    assert result.scope == "engineering_contract_only"
