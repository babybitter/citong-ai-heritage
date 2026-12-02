"""Token integrity/time examples only; live current-authority checks are separate."""

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest

from citong.modules.storage.core import StorageFault
from citong.modules.storage.grant_tokens import GrantContext, issue_grant, verify_grant


def grant():
    context = GrantContext(*(uuid4() for _ in range(6)), 1, "a" * 64, "original")
    now = datetime(2026, 12, 2, tzinfo=UTC)
    keys = {"k1": b"a" * 32}
    record, token = issue_grant(context, keys=keys, active_key_id="k1", now=now)
    return context, now, keys, record, token


def test_grant_only_verifies_integrity_and_returns_no_authorization_receipt():
    context, now, keys, record, token = grant()
    assert verify_grant(record, token, keys=keys, now=now, current_context=context) is None
    assert len(token) <= 256 and "http" not in token
    assert record.nonce_sha256 not in token


@pytest.mark.parametrize(
    "field",
    [
        "project_id",
        "account_id",
        "actor_subject_id",
        "file_id",
        "capture_id",
        "object_id",
        "generation",
        "sha256",
        "representation",
    ],
)
def test_context_changes_cannot_rebind_a_valid_grant(field):
    context, now, keys, record, token = grant()
    value = {"generation": 2, "sha256": "b" * 64, "representation": "thumbnail"}.get(field, uuid4())
    altered = replace(context, **{field: value})
    with pytest.raises(StorageFault, match="DOWNLOAD_GRANT_SCOPE_MISMATCH"):
        verify_grant(record, token, keys=keys, now=now, current_context=altered)
    # Even if the stored signed binding were replaced, its old MAC would fail.
    with pytest.raises(StorageFault, match="DOWNLOAD_GRANT_INVALID"):
        verify_grant(
            replace(record, context=altered), token, keys=keys, now=now, current_context=altered
        )


@pytest.mark.parametrize(
    "change", ["signature", "nonce", "id", "key_id", "version", "trailing", "unicode"]
)
def test_malformed_or_tampered_tokens_reject(change):
    context, now, keys, record, token = grant()
    parts = token.split(".")
    if change == "signature":
        parts[4] = ("A" if parts[4][0] != "A" else "B") + parts[4][1:]
    elif change == "nonce":
        parts[3] = ("A" if parts[3][0] != "A" else "B") + parts[3][1:]
    elif change == "id":
        parts[2] = str(uuid4())
    elif change == "key_id":
        parts[1] = "k2"
    elif change == "version":
        parts[0] = "ctg0"
    else:
        parts[4] += "\n" if change == "trailing" else "额外"
    with pytest.raises(StorageFault, match="DOWNLOAD_GRANT_INVALID"):
        verify_grant(record, ".".join(parts), keys=keys, now=now, current_context=context)


def test_expiration_is_bound_and_revocation_or_not_yet_valid_rejects():
    context, now, keys, record, token = grant()
    for at in [record.expires_at, now - timedelta(microseconds=1)]:
        with pytest.raises(StorageFault, match="DOWNLOAD_GRANT_EXPIRED"):
            verify_grant(record, token, keys=keys, now=at, current_context=context)
    with pytest.raises(StorageFault, match="DOWNLOAD_GRANT_REVOKED"):
        verify_grant(record, token, keys=keys, now=now, current_context=context, revoked=True)
    with pytest.raises(StorageFault, match="DOWNLOAD_GRANT_INVALID"):
        verify_grant(
            replace(record, expires_at=record.expires_at + timedelta(seconds=60)),
            token,
            keys=keys,
            now=now,
            current_context=context,
        )


def test_rotation_keeps_old_grants_verifiable_only_with_retained_key():
    context, now, keys, record, token = grant()
    rotating = {**keys, "k2": b"b" * 32}
    verify_grant(record, token, keys=rotating, now=now, current_context=context)
    new, new_token = issue_grant(context, keys=rotating, active_key_id="k2", now=now)
    verify_grant(new, new_token, keys=rotating, now=now, current_context=context)
    with pytest.raises(StorageFault, match="DOWNLOAD_GRANT_KEY_UNAVAILABLE"):
        verify_grant(record, token, keys={"k2": b"b" * 32}, now=now, current_context=context)


@pytest.mark.parametrize("lifetime", [0, -1, True, 301, 1.5])
def test_grant_lifetime_cannot_disable_expiry(lifetime):
    context, now, keys, _, _ = grant()
    with pytest.raises(StorageFault, match="DOWNLOAD_GRANT_CONTEXT_INVALID"):
        issue_grant(context, keys=keys, active_key_id="k1", now=now, lifetime_seconds=lifetime)
