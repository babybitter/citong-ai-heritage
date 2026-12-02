"""Pure report examples. The separate T034 probe uses actual T033 PG reader output."""

import copy
import hashlib
import json
from dataclasses import FrozenInstanceError, replace
from datetime import UTC, datetime, timedelta
from uuid import UUID

import pytest

from citong.modules.reports.snapshot_contract import (
    ReferenceMaterial,
    bind_t033_read,
    make_draft,
    publish_contract,
    review_contract,
    void_contract,
)
from citong.modules.state_contracts import (
    BY_ID,
    ContractContext,
    ContractViolation,
    ExactReference,
    StateToken,
    VersionConflict,
)

P = UUID(int=1)
AUTHOR, COLLECTOR, REVIEWER, PUBLISHER = [UUID(int=i) for i in (2, 3, 4, 5)]
NOW = datetime(2026, 12, 2, 5, tzinfo=UTC)


def structural_read_fixture():
    """DTO shape only; these IDs/bytes are NOT actual database or site evidence."""
    original, work, capture, space, annotation = [UUID(int=i) for i in (10, 11, 12, 13, 14)]
    manifest = {
        "files": [
            {"file_id": str(f), "capture_id": str(capture), "role": role}
            for f, role in [(original, "detail"), (work, "preview")]
        ],
        "annotations": [str(annotation)],
    }
    text = json.dumps(manifest, sort_keys=True)
    files = [
        {
            "role": role,
            "capture_id": capture,
            "file": {
                "id": f,
                "project_id": P,
                "sha256": "a" * 64,
                "byte_state": "local_bytes_verified",
                "source_kind": "generated_fixture",
            },
            "capture": {
                "id": capture,
                "project_id": P,
                "allowed_uses": ["store", "review"],
                "privacy_state": "reviewed_clear",
            },
        }
        for f, role in [(original, "detail"), (work, "preview")]
    ]
    return {
        "id": UUID(int=15),
        "manifest": manifest,
        "manifest_text": text,
        "manifest_sha256": hashlib.sha256(text.encode()).hexdigest(),
        "files": files,
        "annotations": [
            {
                "annotation": {
                    "id": annotation,
                    "project_id": P,
                    "working_image_id": work,
                    "coordinate_space_id": space,
                },
                "coordinate_space": {"id": space, "project_id": P, "working_image_id": work},
            }
        ],
    }


def example_draft(**changes):
    raw = structural_read_fixture()
    binding = bind_t033_read(P, raw["id"], raw)
    content = {
        "title": "SIM engineering report",
        "body": "Visible appearance; no professional conclusion",
        "scope": "SIM only",
        "audience": "engineering review",
        "limitations": "No real professional decision",
        "sections": ["old knowledge quotation"],
    }
    values = {
        "project_id": P,
        "report_id": UUID(int=20),
        "version_id": UUID(int=21),
        "revision_number": 1,
        "content": content,
        "evidence": (binding,),
        "references": (
            ExactReference(P, "observation", UUID(int=30), 2),
            ExactReference(P, "decision", UUID(int=31), 1),
            ExactReference(P, "knowledge", UUID(int=32), 1),
        ),
        "authors": frozenset({AUTHOR}),
        "evidence_actors": frozenset({COLLECTOR}),
    }
    values["reference_materials"] = (
        ReferenceMaterial(
            values["references"][2],
            "SIM knowledge source v1; no actual professional content",
            "old knowledge quotation",
            "contract fixture only",
        ),
    )
    values.update(changes)
    return make_draft(**values), values


def context(draft, transition):
    return ContractContext(frozenset(BY_ID[transition].conditions), draft.references)


def reviewed(draft, reviewer=REVIEWER):
    token = StateToken(P, "report", draft.version_id, "in_review", 2)
    return review_contract(
        draft, token, reviewer=reviewer, reviewed_at=NOW, context=context(draft, "report.approve")
    )


def published(draft, review=None, **changes):
    review = review or reviewed(draft)
    values = {
        "publisher": PUBLISHER,
        "published_at": NOW + timedelta(minutes=1),
        "expected_version": review.state_after.version,
        "current_reference_heads": {
            (x.kind, x.id): (x.version, x.sha256) for x in draft.references
        },
        "context": context(draft, "report.publish"),
    }
    values.update(changes)
    return publish_contract(draft, review, review.state_after, **values)


def test_old_published_bytes_survive_caller_edits_and_new_knowledge_version():
    draft, values = example_draft()
    snapshot = published(draft)
    before = snapshot.payload
    values["content"]["body"] = "new caller text"
    values["content"]["sections"].append("new section")
    new_knowledge = replace(values["references"][2], version=2)
    assert new_knowledge.version == 2
    assert snapshot.payload == before
    document = json.loads(snapshot.payload)
    assert document["draft"]["references"][-1]["version"] == 1
    assert document["draft"]["content"]["body"] != values["content"]["body"]
    assert hashlib.sha256(snapshot.payload).hexdigest() == snapshot.sha256
    assert snapshot.scope == "engineering_contract_only"
    with pytest.raises(FrozenInstanceError):
        snapshot.payload = b"replaced"


@pytest.mark.parametrize("actor", [AUTHOR, COLLECTOR])
def test_author_or_same_stable_evidence_actor_cannot_review_contract(actor):
    draft, _ = example_draft()
    with pytest.raises(ContractViolation, match="REPORT_SELF_REVIEW"):
        reviewed(draft, reviewer=actor)


def test_reviewer_cannot_publish_but_original_author_can_publish_after_other_review():
    draft, _ = example_draft()
    with pytest.raises(ContractViolation, match="REPORT_REVIEWER_CANNOT_PUBLISH"):
        published(draft, publisher=REVIEWER)
    assert published(draft, publisher=AUTHOR).revision_number == 1


@pytest.mark.parametrize("kind", ["observation", "decision", "evidence_snapshot"])
def test_source_change_after_review_requires_new_review_binding(kind):
    draft, _ = example_draft()
    heads = {(x.kind, x.id): (x.version, x.sha256) for x in draft.references}
    ref = next(x for x in draft.references if x.kind == kind)
    heads[(ref.kind, ref.id)] = (999, "b" * 64)
    with pytest.raises(ContractViolation, match="REPORT_SOURCE_CHANGED_AFTER_REVIEW"):
        published(draft, current_reference_heads=heads)


def test_editing_reviewed_content_invalidates_old_review_even_at_same_version_identity():
    draft, values = example_draft()
    review = reviewed(draft)
    values["content"]["body"] = "corrected draft content"
    updated = make_draft(**values)
    with pytest.raises(ContractViolation, match="REPORT_REVIEW_STALE"):
        published(updated, review=review)


def test_stale_expected_resource_version_is_not_replayed_as_new_publication():
    draft, _ = example_draft()
    with pytest.raises(VersionConflict):
        published(draft, expected_version=2)


def test_revision_and_void_are_new_immutable_artifacts_not_changes_to_published_bytes():
    draft, values = example_draft()
    old = published(draft)
    before = old.payload
    values.update(version_id=UUID(int=22), revision_number=2, predecessor=old)
    values["content"]["body"] = "SIM revised wording"
    revision = make_draft(**values)
    assert revision.predecessor_digest == old.sha256
    assert published(revision).version_id != old.version_id
    event = void_contract(
        old,
        expected_digest=old.sha256,
        reason="SIM correction",
        occurred_at=NOW + timedelta(days=1),
    )
    assert event.published_digest == old.sha256
    assert old.payload == before and old.state_after.state == "published"
    values["version_id"] = old.version_id
    with pytest.raises(ContractViolation, match="REPORT_LINEAGE_INVALID"):
        make_draft(**values)
    with pytest.raises(ContractViolation, match="REPORT_VOID_TIME_INVALID"):
        void_contract(
            old, expected_digest=old.sha256, reason="SIM invalid chronology", occurred_at=NOW
        )


@pytest.mark.parametrize(
    "change", ["missing", "hash", "file_scope", "members", "space", "unverified"]
)
def test_binding_rejects_missing_or_inconsistent_t033_read_results(change):
    raw = structural_read_fixture()
    sid = raw["id"]
    if change == "missing":
        raw = None
    elif change == "hash":
        raw["manifest_sha256"] = "b" * 64
    elif change == "file_scope":
        raw["files"][0]["file"]["project_id"] = UUID(int=999)
    elif change == "members":
        raw["files"].pop()
    elif change == "space":
        raw["annotations"][0]["coordinate_space"]["working_image_id"] = UUID(int=999)
    elif change == "unverified":
        raw["files"][0]["file"]["byte_state"] = "unverified"
    with pytest.raises(ContractViolation):
        bind_t033_read(P, sid, raw)


def test_bound_snapshot_copies_manifest_and_retains_actual_annotation_version_ids():
    raw = structural_read_fixture()
    original = copy.deepcopy(raw)
    result = bind_t033_read(P, raw["id"], raw)
    raw["manifest"]["annotations"].clear()
    assert json.loads(result.manifest_text) == original["manifest"]
    assert str(result.annotations[0].id) == original["manifest"]["annotations"][0]


def test_report_rejects_cross_project_refs_incomplete_actors_and_nonfinite_content():
    _, values = example_draft()
    for changes in [
        {"references": (ExactReference(UUID(int=999), "decision", UUID(int=31), 1),)},
        {"evidence_actors": frozenset()},
        {"content": dict(values["content"], extra=float("nan"))},
        {"evidence": (UUID(int=15),)},
    ]:
        with pytest.raises(ContractViolation):
            make_draft(**dict(values, **changes))
    with pytest.raises(ContractViolation, match="REFERENCE_RESOLVER_MISMATCH"):
        ExactReference(P, "decision", UUID(int=31), 1, resolution="t033_reader")


def test_contract_rejects_changed_out_of_band_metadata_or_missing_qualification():
    draft, _ = example_draft()
    token = StateToken(P, "report", draft.version_id, "in_review", 2)
    with pytest.raises(ContractViolation, match="REPORT_DRAFT_MISMATCH"):
        review_contract(
            replace(draft, report_id=UUID(int=999)),
            token,
            reviewer=REVIEWER,
            reviewed_at=NOW,
            context=context(draft, "report.approve"),
        )
    ctx = context(draft, "report.approve")
    with pytest.raises(ContractViolation, match="PRECONDITION_MISSING"):
        review_contract(
            draft,
            token,
            reviewer=REVIEWER,
            reviewed_at=NOW,
            context=replace(
                ctx, satisfied=ctx.satisfied - {"current_qualification_and_appointment"}
            ),
        )


def test_optional_sources_need_exact_excerpt_but_manual_report_needs_no_fake_model_or_knowledge():
    _, values = example_draft()
    with pytest.raises(ContractViolation, match="REFERENCE_MATERIAL_MISSING_OR_UNBOUND"):
        make_draft(**dict(values, reference_materials=()))
    manual = make_draft(**dict(values, references=values["references"][:2], reference_materials=()))
    assert not any(x.kind in {"knowledge", "model"} for x in manual.references)
    material = replace(values["reference_materials"][0], source_reference="")
    with pytest.raises(ContractViolation, match="REFERENCE_EXCERPT_AND_SOURCE_REQUIRED"):
        make_draft(**dict(values, reference_materials=(material,)))
