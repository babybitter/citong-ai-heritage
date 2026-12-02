"""T034 immutable report examples; no real publication, signatures, FK or rendering.

T033 reader results may be structurally bound here. Future decision/knowledge
references remain explicitly contract_fixture until their domain readers exist.
No UUID, digest, ContractContext or artifact from this module grants access.
"""

import hashlib
import json
from dataclasses import asdict, dataclass
from datetime import datetime
from uuid import UUID

from citong.modules.state_contracts import (
    CONTRACT_SCOPE,
    ContractContext,
    ContractViolation,
    ExactReference,
    StateCommand,
    StateToken,
    evaluate_contract,
    positive,
)


def _time(value):
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        raise ContractViolation("AWARE_TIME_REQUIRED")
    return value.isoformat()


def _json(value):
    def encode(item):
        if isinstance(item, UUID):
            return str(item)
        if isinstance(item, datetime):
            return _time(item)
        raise TypeError("unsupported_contract_value")

    try:
        return json.dumps(
            value,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
            default=encode,
        ).encode("utf-8")
    except (TypeError, ValueError) as error:
        raise ContractViolation("CONTENT_NOT_CANONICAL_JSON") from error


def _hash(payload):
    return hashlib.sha256(payload).hexdigest()


def _uuid(value):
    try:
        return value if isinstance(value, UUID) else UUID(str(value))
    except (ValueError, TypeError) as error:
        raise ContractViolation("EVIDENCE_ID_INVALID") from error


@dataclass(frozen=True)
class EvidenceBinding:
    reference: ExactReference
    manifest_text: str
    files: tuple[ExactReference, ...]
    annotations: tuple[ExactReference, ...]
    coordinate_spaces: tuple[ExactReference, ...]
    source_kinds: tuple[str, ...]


@dataclass(frozen=True)
class ReferenceMaterial:
    """Exact optional source excerpt, never a floating URL or latest pointer."""

    reference: ExactReference
    source_reference: str
    excerpt: str
    limitations: str


def bind_t033_read(project_id: UUID, snapshot_id: UUID, record):
    """Only call with trusted read_snapshot(project_id, snapshot_id) output.

    Structural verification of a read result, not a database read or byte upload
    verification. PG manifest::text hashing is retained, not reserialized.
    """
    try:
        if record is None or _uuid(record["id"]) != snapshot_id:
            raise ContractViolation("EVIDENCE_SNAPSHOT_NOT_FOUND")
        text = record["manifest_text"]
        manifest = record["manifest"]
        if json.loads(text) != manifest or _hash(text.encode("utf-8")) != record["manifest_sha256"]:
            raise ContractViolation("EVIDENCE_MANIFEST_MISMATCH")
        files = record["files"]
        if not files:
            raise ContractViolation("EVIDENCE_EMPTY")
        actual_files = []
        file_refs = []
        sources = set()
        for row in files:
            item, capture = row["file"], row["capture"]
            if (
                _uuid(item["project_id"]) != project_id
                or _uuid(capture["project_id"]) != project_id
            ):
                raise ContractViolation("CROSS_PROJECT_REFERENCE")
            if (
                item["byte_state"] not in {"local_bytes_verified", "storage_confirmed"}
                or not {"store", "review"}.issubset(capture["allowed_uses"])
                or capture["privacy_state"] == "unknown"
            ):
                raise ContractViolation("EVIDENCE_NOT_READY")
            actual_files.append(
                {
                    "file_id": str(item["id"]),
                    "capture_id": str(row["capture_id"]),
                    "role": row["role"],
                }
            )
            if _uuid(capture["id"]) != _uuid(row["capture_id"]):
                raise ContractViolation("EVIDENCE_CAPTURE_MISMATCH")
            file_refs.append(
                ExactReference(
                    project_id,
                    "file",
                    _uuid(item["id"]),
                    sha256=item["sha256"],
                    resolution="t033_reader",
                )
            )
            sources.add(item["source_kind"])
        if sorted(actual_files, key=lambda x: x["file_id"]) != manifest["files"]:
            raise ContractViolation("EVIDENCE_MEMBERS_MISMATCH")
        annotation_refs, spaces = [], []
        file_ids = {ref.id for ref in file_refs}
        for row in record["annotations"]:
            item, space = row["annotation"], row["coordinate_space"]
            if _uuid(item["project_id"]) != project_id or _uuid(space["project_id"]) != project_id:
                raise ContractViolation("CROSS_PROJECT_REFERENCE")
            if (
                _uuid(item["working_image_id"]) not in file_ids
                or _uuid(space["working_image_id"]) != _uuid(item["working_image_id"])
                or _uuid(item["coordinate_space_id"]) != _uuid(space["id"])
            ):
                raise ContractViolation("EVIDENCE_SPACE_MISMATCH")
            annotation_refs.append(
                ExactReference(
                    project_id, "annotation_version", _uuid(item["id"]), resolution="t033_reader"
                )
            )
            spaces.append(
                ExactReference(
                    project_id, "coordinate_space", _uuid(space["id"]), resolution="t033_reader"
                )
            )
        if sorted(str(ref.id) for ref in annotation_refs) != manifest["annotations"]:
            raise ContractViolation("EVIDENCE_ANNOTATIONS_MISMATCH")
        reference = ExactReference(
            project_id,
            "evidence_snapshot",
            snapshot_id,
            sha256=record["manifest_sha256"],
            resolution="t033_reader",
        )
        return EvidenceBinding(
            reference,
            text,
            tuple(file_refs),
            tuple(annotation_refs),
            tuple(spaces),
            tuple(sorted(sources)),
        )
    except (KeyError, TypeError, AttributeError, json.JSONDecodeError) as error:
        raise ContractViolation("EVIDENCE_READ_SHAPE_INVALID") from error


@dataclass(frozen=True)
class DraftReport:
    project_id: UUID
    report_id: UUID
    version_id: UUID
    revision_number: int
    content_bytes: bytes
    fingerprint: str
    references: tuple[ExactReference, ...]
    authors: frozenset[UUID]
    evidence_actors: frozenset[UUID]
    predecessor_digest: str | None
    scope: str = CONTRACT_SCOPE


@dataclass(frozen=True)
class ReportReview:
    version_id: UUID
    draft_fingerprint: str
    reviewer: UUID
    reviewed_at: datetime
    state_after: StateToken
    scope: str = CONTRACT_SCOPE


@dataclass(frozen=True)
class PublishedSnapshot:
    project_id: UUID
    report_id: UUID
    version_id: UUID
    revision_number: int
    payload: bytes
    sha256: str
    state_after: StateToken
    scope: str = CONTRACT_SCOPE


@dataclass(frozen=True)
class VoidEvent:
    report_id: UUID
    version_id: UUID
    published_digest: str
    reason: str
    occurred_at: datetime
    scope: str = CONTRACT_SCOPE


def make_draft(
    *,
    project_id,
    report_id,
    version_id,
    revision_number,
    content,
    evidence,
    references,
    authors,
    evidence_actors,
    predecessor=None,
    reference_materials=(),
):
    """Freeze caller-owned values by serialization; future references are labelled."""
    if not all(isinstance(v, UUID) for v in (project_id, report_id, version_id)) or not positive(
        revision_number
    ):
        raise ContractViolation("REPORT_ID_OR_VERSION_INVALID")
    if (
        not isinstance(evidence, tuple)
        or not evidence
        or not all(isinstance(x, EvidenceBinding) for x in evidence)
    ):
        raise ContractViolation("BOUND_EVIDENCE_REQUIRED")
    if not isinstance(references, tuple) or not all(
        isinstance(x, ExactReference) for x in references
    ):
        raise ContractViolation("EXACT_REFERENCE_REQUIRED")
    if (
        not isinstance(authors, frozenset)
        or not authors
        or not isinstance(evidence_actors, frozenset)
        or not evidence_actors
        or not all(isinstance(x, UUID) for x in authors | evidence_actors)
    ):
        raise ContractViolation("COMPLETE_STABLE_ACTORS_REQUIRED")
    if predecessor is None:
        if revision_number != 1:
            raise ContractViolation("REPORT_PREDECESSOR_REQUIRED")
    elif (
        predecessor.scope != CONTRACT_SCOPE
        or _hash(predecessor.payload) != predecessor.sha256
        or predecessor.project_id != project_id
        or predecessor.report_id != report_id
        or predecessor.version_id == version_id
        or revision_number != predecessor.revision_number + 1
    ):
        raise ContractViolation("REPORT_LINEAGE_INVALID")
    refs = tuple(x.reference for x in evidence) + references
    if any(x.project_id != project_id for x in refs):
        raise ContractViolation("CROSS_PROJECT_REFERENCE")
    if not {"observation", "decision", "evidence_snapshot"}.issubset({x.kind for x in refs}):
        raise ContractViolation("REPORT_DECISION_AND_EVIDENCE_REQUIRED")
    identities = [(x.kind, x.id, x.version) for x in refs]
    if len(identities) != len(set(identities)):
        raise ContractViolation("DUPLICATE_REFERENCE")
    optional = {
        ref for ref in references if ref.kind in {"knowledge", "model", "template", "configuration"}
    }
    if not isinstance(reference_materials, tuple) or not all(
        isinstance(x, ReferenceMaterial) for x in reference_materials
    ):
        raise ContractViolation("REFERENCE_MATERIAL_INVALID")
    if (
        len(reference_materials) != len(optional)
        or {x.reference for x in reference_materials} != optional
    ):
        raise ContractViolation("REFERENCE_MATERIAL_MISSING_OR_UNBOUND")
    if any(
        not isinstance(value, str) or not value.strip()
        for item in reference_materials
        for value in (item.source_reference, item.excerpt, item.limitations)
    ):
        raise ContractViolation("REFERENCE_EXCERPT_AND_SOURCE_REQUIRED")
    if not isinstance(content, dict) or not all(
        isinstance(content.get(k), str) and content[k].strip()
        for k in ("title", "body", "scope", "audience", "limitations")
    ):
        raise ContractViolation("REPORT_CONTENT_REQUIRED")
    document = {
        "scope": CONTRACT_SCOPE,
        "project_id": project_id,
        "report_id": report_id,
        "version_id": version_id,
        "revision_number": revision_number,
        "content": content,
        "references": [asdict(x) for x in refs],
        "reference_materials": [asdict(x) for x in reference_materials],
        "evidence_manifests": [x.manifest_text for x in evidence],
        "source_kinds": sorted({kind for x in evidence for kind in x.source_kinds}),
        "authors": sorted(str(x) for x in authors),
        "evidence_actors": sorted(str(x) for x in evidence_actors),
        "predecessor_digest": predecessor.sha256 if predecessor else None,
    }
    payload = _json(document)
    return DraftReport(
        project_id,
        report_id,
        version_id,
        revision_number,
        payload,
        _hash(payload),
        refs,
        authors,
        evidence_actors,
        predecessor.sha256 if predecessor else None,
    )


def _context(draft, context: ContractContext):
    if context.references != draft.references:
        raise ContractViolation("REPORT_CONTEXT_REFERENCE_MISMATCH")
    if draft.scope != CONTRACT_SCOPE or _hash(draft.content_bytes) != draft.fingerprint:
        raise ContractViolation("REPORT_DRAFT_MISMATCH")
    content = json.loads(draft.content_bytes)
    expected = {
        "project_id": str(draft.project_id),
        "report_id": str(draft.report_id),
        "version_id": str(draft.version_id),
        "revision_number": draft.revision_number,
        "references": json.loads(_json([asdict(x) for x in draft.references])),
        "authors": sorted(str(x) for x in draft.authors),
        "evidence_actors": sorted(str(x) for x in draft.evidence_actors),
    }
    if any(content.get(key) != value for key, value in expected.items()):
        raise ContractViolation("REPORT_DRAFT_MISMATCH")


def review_contract(draft, current, *, reviewer, reviewed_at, context):
    _context(draft, context)
    _time(reviewed_at)
    if not isinstance(reviewer, UUID) or reviewer in draft.authors | draft.evidence_actors:
        raise ContractViolation("REPORT_SELF_REVIEW")
    if current.object_id != draft.version_id or current.project_id != draft.project_id:
        raise ContractViolation("REPORT_VERSION_MISMATCH")
    command = StateCommand(
        draft.project_id,
        "report",
        draft.version_id,
        "report.approve",
        current.version,
        "SIM contract review; not professional signoff",
    )
    proposal = evaluate_contract(current, command, context)
    return ReportReview(draft.version_id, draft.fingerprint, reviewer, reviewed_at, proposal.after)


def publish_contract(
    draft,
    review,
    current,
    *,
    publisher,
    published_at,
    expected_version,
    current_reference_heads,
    context,
):
    """Current heads come from locked future readers, never browser-provided maps."""
    _context(draft, context)
    _time(published_at)
    if not isinstance(publisher, UUID) or publisher == review.reviewer:
        raise ContractViolation("REPORT_REVIEWER_CANNOT_PUBLISH")
    if (
        review.scope != CONTRACT_SCOPE
        or review.version_id != draft.version_id
        or review.draft_fingerprint != draft.fingerprint
        or current != review.state_after
        or published_at < review.reviewed_at
    ):
        raise ContractViolation("REPORT_REVIEW_STALE")
    for ref in draft.references:
        if ref.kind in {"observation", "evidence_snapshot", "decision"}:
            expected = (ref.version, ref.sha256)
            if current_reference_heads.get((ref.kind, ref.id)) != expected:
                raise ContractViolation("REPORT_SOURCE_CHANGED_AFTER_REVIEW")
    command = StateCommand(
        draft.project_id,
        "report",
        draft.version_id,
        "report.publish",
        expected_version,
        "SIM contract publication; not a production report",
    )
    proposal = evaluate_contract(current, command, context)
    payload = _json(
        {
            "scope": CONTRACT_SCOPE,
            "draft": json.loads(draft.content_bytes),
            "draft_fingerprint": draft.fingerprint,
            "review": {"reviewer": review.reviewer, "reviewed_at": review.reviewed_at},
            "publication": {"publisher": publisher, "published_at": published_at},
            "resource_version": proposal.after.version,
        }
    )
    return PublishedSnapshot(
        draft.project_id,
        draft.report_id,
        draft.version_id,
        draft.revision_number,
        payload,
        _hash(payload),
        proposal.after,
    )


def void_contract(snapshot, *, expected_digest, reason, occurred_at):
    """An append-only contract event; real void authorization is still unimplemented."""
    _time(occurred_at)
    if expected_digest != snapshot.sha256 or _hash(snapshot.payload) != snapshot.sha256:
        raise ContractViolation("REPORT_PUBLISHED_DIGEST_MISMATCH")
    if not isinstance(reason, str) or not reason.strip():
        raise ContractViolation("REASON_REQUIRED")
    published_at = datetime.fromisoformat(
        json.loads(snapshot.payload)["publication"]["published_at"]
    )
    if occurred_at < published_at:
        raise ContractViolation("REPORT_VOID_TIME_INVALID")
    return VoidEvent(snapshot.report_id, snapshot.version_id, snapshot.sha256, reason, occurred_at)
