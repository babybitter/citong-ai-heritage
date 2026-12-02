"""Obligations of a SERVER-registered T047 capture context reader.

There is deliberately no default reader and no HTTP flag enabling a SIM reader.
Unknown source is user_provided. A file hash never attests a field observation.
"""

import json
from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path
from typing import Protocol

from citong.modules.observations.models import AssetReference
from citong.modules.storage.core import StorageFault

KNOWN_FIXTURES = {
    row["file_sha256"]: row
    for row in json.loads(
        Path(__file__).with_name("known-fixtures.json").read_text(encoding="utf8")
    )["fixtures"]
}
PURPOSE_TO_EVIDENCE_USES = {
    "inspection": frozenset({"capture", "store", "review"}),
    "review": frozenset({"review"}),
    "report": frozenset({"report"}),
    "training": frozenset({"train"}),
}


def permitted_uses(purpose, explicit_evidence_uses):
    """Mapping AND a separately resolved current evidence-use record, never just a purpose string."""
    mapped = PURPOSE_TO_EVIDENCE_USES.get(purpose)
    if not mapped or not mapped.issubset(explicit_evidence_uses):
        raise StorageFault("UPLOAD_CONTEXT_UNAVAILABLE")
    return tuple(sorted(mapped))


@dataclass(frozen=True)
class CaptureContext:
    asset: AssetReference
    context_reference: str
    privacy_state: str
    privacy_reference: str
    allowed_uses: tuple[str, ...]
    authorization_reference: str
    retention_basis: str
    limitations: str
    captured_at: datetime | None = None
    capture_time_source: str = "unknown"
    time_certainty: str = "unknown"
    retain_until: datetime | None = None
    source_kind: str = "user_provided"
    source_reference: str = "server-received user material; field source unverified"
    field_verification_reference: str | None = None

    def __post_init__(self):
        text_fields = (
            self.context_reference,
            self.privacy_reference,
            self.authorization_reference,
            self.retention_basis,
            self.limitations,
            self.source_reference,
        )
        if (
            not isinstance(self.asset, AssetReference)
            or any(not isinstance(v, str) or not v.strip() or len(v) > 2000 for v in text_fields)
            or self.privacy_state not in {"unknown", "reviewed_clear", "restricted", "redacted"}
            or self.source_kind not in {"user_provided", "generated_fixture", "field_record"}
            or not isinstance(self.allowed_uses, tuple)
            or len(set(self.allowed_uses)) != len(self.allowed_uses)
            or not {"capture", "store", "review"}.issubset(self.allowed_uses)
            or not set(self.allowed_uses).issubset(
                {"capture", "store", "review", "report", "train", "public", "third_party"}
            )
        ):
            raise StorageFault("UPLOAD_CONTEXT_UNAVAILABLE")
        if self.source_kind == "field_record" and not self.field_verification_reference:
            raise StorageFault("UPLOAD_CONTEXT_UNAVAILABLE")
        if self.captured_at is None:
            if (self.capture_time_source, self.time_certainty) != ("unknown", "unknown"):
                raise StorageFault("UPLOAD_CONTEXT_UNAVAILABLE")
        elif (
            not isinstance(self.captured_at, datetime)
            or self.captured_at.tzinfo is None
            or self.capture_time_source not in {"exif", "manual"}
            or self.time_certainty not in {"known", "estimated"}
        ):
            raise StorageFault("UPLOAD_CONTEXT_UNAVAILABLE")
        if self.source_kind == "generated_fixture" and self.captured_at is not None:
            raise StorageFault("UPLOAD_CONTEXT_UNAVAILABLE")
        if self.retain_until is not None and (
            not isinstance(self.retain_until, datetime) or self.retain_until.tzinfo is None
        ):
            raise StorageFault("UPLOAD_CONTEXT_UNAVAILABLE")

    def for_actual_bytes(self, sha256, upload_id):
        known = KNOWN_FIXTURES.get(sha256)
        if known:
            return replace(
                self,
                source_kind="generated_fixture",
                source_reference=known["source_reference"],
                captured_at=None,
                capture_time_source="unknown",
                time_certainty="unknown",
                field_verification_reference=None,
            )
        if self.source_kind == "field_record":
            # Only an authoritative exact-file record may reach this branch.
            return self
        if self.source_kind == "generated_fixture":
            return (
                self  # A trusted derived-source record can preserve non-catalogue synthetic bytes.
            )
        return replace(
            self,
            source_kind="user_provided",
            source_reference=f"upload:{upload_id}; field source unverified",
            field_verification_reference=None,
        )


class UploadContextReader(Protocol):
    def resolve(self, connection, decision, *, asset_ref, capture_claim, sha256) -> CaptureContext:
        """Lock actual context/asset ancestors/privacy/use/retention records; validate exact refs.

        Permission must be reread against DB time AFTER the final wait. No outbound
        IO; the caller rechecks its locked session after this method. A supplied
        text reference or EXIF timestamp is never itself a clearance/field proof.
        """
        ...

    def assert_result_visible(self, connection, decision, intent, result):
        """Recheck exact current context and file/capture linkage before old result is visible."""
        ...
