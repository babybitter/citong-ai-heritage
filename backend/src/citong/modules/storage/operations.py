"""Persistent T037 key lookup inside the existing T036 command boundary.

Lookup never answers a key-specific conflict/pending/expired response. Those are
interpreted only after Authorization.command has checked current task authority.
"""

import hashlib
import hmac
from dataclasses import dataclass, field
from uuid import uuid4

from sqlalchemy import text

from citong.modules.authorization.models import CommandLookup, ResourceRef
from citong.modules.authorization.policy import deny
from citong.modules.evidence.repository import _ns
from citong.modules.storage.commands import OperationRequest, canonical_json
from citong.modules.storage.core import StorageFault
from citong.modules.storage.grant_tokens import KEY_ID


@dataclass(frozen=True)
class IdempotencyKeys:
    epoch: int
    active_key_id: str
    keys: dict[str, bytes] = field(repr=False)

    def __post_init__(self):
        if (
            type(self.epoch) is not int
            or self.epoch < 1
            or not isinstance(self.active_key_id, str)
            or not KEY_ID.fullmatch(self.active_key_id)
            or not self.keys
            or self.active_key_id not in self.keys
            or any(
                not isinstance(k, str)
                or not KEY_ID.fullmatch(k)
                or not isinstance(v, bytes)
                or len(v) != 32
                for k, v in self.keys.items()
            )
        ):
            raise StorageFault("IDEMPOTENCY_CONFIGURATION_INVALID")
        # A caller cannot mutate the original input dict during a lookup.
        object.__setattr__(self, "keys", dict(self.keys))


def scope_values(scope):
    return {
        "project": scope.project_id,
        "actor": scope.actor_subject_id,
        "account": scope.account_id,
        "action": scope.action,
        "kind": scope.target.kind,
        "target": scope.target.id,
    }


def _scope_json(scope):
    return canonical_json({key: str(value) for key, value in scope_values(scope).items()})


SCOPE_WHERE = (
    "project_id=:project AND actor_subject_id=:actor AND account_id=:account "
    "AND action=:action AND target_kind=:kind AND target_id=:target"
)


def key_commitment(key):
    """Non-secret configuration identity for a uniformly random 256-bit key.

    An ID alone cannot detect accidentally replaced key material. Never use this
    commitment as an idempotency digest or permit low-entropy passwords as keys.
    """
    return hmac.digest(key, b"citong-idempotency-key-material-v1", "sha256").hex()


class UploadCommandPolicy:
    action = "capture.execute"

    def __init__(self, *, schema, keys, context_reader):
        self.ns = _ns(schema)
        self.keys = keys
        self.context_reader = context_reader

    def _epoch(self, connection):
        return (
            connection.execute(
                text(f"SELECT * FROM {self.ns}.storage_key_epochs WHERE name='upload' FOR SHARE")
            )
            .mappings()
            .one_or_none()
        )

    def _ready_keys(self, epoch):
        return bool(
            epoch
            and epoch["epoch"] == self.keys.epoch
            and epoch["active_key_id"] == self.keys.active_key_id
            and set(epoch["required_key_ids"]).issubset(self.keys.keys)
            and all(
                epoch["key_commitments"].get(name) == key_commitment(self.keys.keys[name])
                for name in epoch["required_key_ids"]
            )
        )

    def _digests(self, scope, request):
        value = (
            b"citong-idempotency-T037-v1\0"
            + _scope_json(scope)
            + b"\0"
            + request.key.encode("ascii")
        )
        return {
            name: hmac.digest(key, value, "sha256").hex()
            for name, key in sorted(self.keys.keys.items())
        }

    def lock_scope_and_lookup(self, connection, scope, request):
        if not isinstance(request, OperationRequest):
            deny("REQUEST_VALIDATION_FAILED", 422)
        if scope.target.kind not in {"upload_collection", "upload_intent"}:
            deny("RESOURCE_UNAVAILABLE", 404)
        # Key ID deliberately absent. Rotation and all HTTP suboperations share this lock.
        lock_id = int.from_bytes(
            hashlib.sha256(_scope_json(scope)).digest()[:8], "big", signed=True
        )
        connection.execute(text("SELECT pg_advisory_xact_lock(:id)"), {"id": lock_id})
        epoch = self._epoch(connection)
        if scope.target.kind == "upload_intent":
            intent = (
                connection.execute(
                    text(
                        f"SELECT * FROM {self.ns}.upload_intents WHERE project_id=:project AND id=:id"
                    ),
                    {"project": scope.project_id, "id": scope.target.id},
                )
                .mappings()
                .one_or_none()
            )
            if not intent or (intent["account_id"], intent["actor_subject_id"]) != (
                scope.account_id,
                scope.actor_subject_id,
            ):
                deny("RESOURCE_UNAVAILABLE", 404)
            # Immutable relation preview only. Task/ancestors are locked by the
            # Authorization boundary BEFORE the caller locks the intent/result.
            authority = ResourceRef(intent["context_kind"], intent["context_id"])
        else:
            payload = request.payload()
            ref = payload.get("context_ref", {})
            if ref.get("project_id") != str(scope.project_id) or ref.get("object_id") != str(
                scope.target.id
            ):
                deny("RESOURCE_UNAVAILABLE", 404)
            authority = ResourceRef(ref["object_kind"], scope.target.id)
        operation = None
        if self._ready_keys(epoch):
            for key_id, digest in self._digests(scope, request).items():
                row = (
                    connection.execute(
                        text(
                            f"SELECT * FROM {self.ns}.upload_operations WHERE {SCOPE_WHERE} "
                            "AND key_id=:key AND key_digest=:digest FOR UPDATE"
                        ),
                        dict(scope_values(scope), key=key_id, digest=digest),
                    )
                    .mappings()
                    .one_or_none()
                )
                if row:
                    if operation:
                        # An impossible double claim fails closed AFTER current authority.
                        operation = None
                        break
                    operation = row
        if operation and (operation["context_kind"], operation["context_id"]) != (
            authority.kind,
            authority.id,
        ):
            deny("RESOURCE_UNAVAILABLE", 404)
        return CommandLookup(
            scope,
            (authority,),
            operation["id"] if operation else None,
            operation["state"] if operation else "new",
        )

    def check_result_visibility(self, connection, lookup, decisions):
        row = self.operation(connection, lookup)
        if row["result_upload_id"]:
            intent = (
                connection.execute(
                    text(
                        f"SELECT * FROM {self.ns}.upload_intents WHERE project_id=:p AND id=:id FOR UPDATE"
                    ),
                    {"p": lookup.scope.project_id, "id": row["result_upload_id"]},
                )
                .mappings()
                .one_or_none()
            )
            if not intent or (
                intent["account_id"],
                intent["actor_subject_id"],
                intent["context_id"],
                intent["context_kind"],
            ) != (
                lookup.scope.account_id,
                lookup.scope.actor_subject_id,
                row["context_id"],
                row["context_kind"],
            ):
                deny("RESOURCE_UNAVAILABLE", 404)
            # Reader must reload current privacy/purpose/asset links at the last lock.
            self.context_reader.assert_result_visible(
                connection, decisions[0], intent, row["result"]
            )

    def operation(self, connection, lookup):
        row = (
            connection.execute(
                text(
                    f"SELECT * FROM {self.ns}.upload_operations WHERE id=:id AND {SCOPE_WHERE} FOR UPDATE"
                ),
                dict(scope_values(lookup.scope), id=lookup.operation_id),
            )
            .mappings()
            .one_or_none()
        )
        if row is None:
            deny("RESOURCE_UNAVAILABLE", 404)
        return row

    def resolve_or_claim(self, connection, authorized, request):
        """Call ONLY with the result yielded by Authorization.command in its transaction."""
        lookup = authorized.lookup
        epoch = self._epoch(connection)
        if not self._ready_keys(epoch):
            raise StorageFault("IDEMPOTENCY_KEYRING_UNAVAILABLE")
        # Verify all candidate key IDs again; impossible legacy duplicate never becomes a new claim.
        matches = []
        for key_id, digest in self._digests(lookup.scope, request).items():
            matches.extend(
                connection.execute(
                    text(
                        f"SELECT id FROM {self.ns}.upload_operations WHERE {SCOPE_WHERE} "
                        "AND key_id=:key AND key_digest=:digest"
                    ),
                    dict(scope_values(lookup.scope), key=key_id, digest=digest),
                ).scalars()
            )
        if len(matches) > 1 or (matches and matches[0] != lookup.operation_id):
            raise StorageFault("IDEMPOTENCY_STATE_UNAVAILABLE")
        if lookup.operation_id:
            row = self.operation(connection, lookup)
            now = connection.execute(text("SELECT clock_timestamp()")).scalar_one()
            if now >= row["replay_until"] or row["state"] == "expired":
                raise StorageFault("IDEMPOTENCY_WINDOW_EXPIRED")
            if (
                row["canonical_version"] != request.canonical_version
                or row["fingerprint"] != request.fingerprint
            ):
                raise StorageFault("IDEMPOTENCY_PAYLOAD_CONFLICT")
            return row, False
        identity = uuid4()
        context = lookup.authority_refs[0]
        params = dict(
            scope_values(lookup.scope),
            id=identity,
            context_kind=context.kind,
            context_id=context.id,
            key=self.keys.active_key_id,
            epoch=self.keys.epoch,
            digest=self._digests(lookup.scope, request)[self.keys.active_key_id],
            version=request.canonical_version,
            fingerprint=request.fingerprint,
        )
        row = (
            connection.execute(
                text(
                    f"INSERT INTO {self.ns}.upload_operations(id,project_id,actor_subject_id,account_id,action,target_kind,target_id,"
                    "context_kind,context_id,key_id,key_epoch,key_digest,canonical_version,fingerprint,state,replay_until,tombstone_until) "
                    "VALUES(:id,:project,:actor,:account,:action,:kind,:target,:context_kind,:context_id,:key,:epoch,:digest,:version,"
                    ":fingerprint,'in_progress',clock_timestamp()+interval '7 days',clock_timestamp()+interval '37 days') RETURNING *"
                ),
                params,
            )
            .mappings()
            .one()
        )
        return row, True

    def finish(self, connection, operation_id, *, upload_id, result, event_id):
        changed = connection.execute(
            text(
                f"UPDATE {self.ns}.upload_operations SET state='succeeded',result=CAST(:result AS jsonb),"
                "result_upload_id=:upload,committed_event_id=:event WHERE id=:id AND state='in_progress'"
            ),
            {
                "id": operation_id,
                "upload": upload_id,
                "event": event_id,
                "result": canonical_json(result).decode("utf8"),
            },
        ).rowcount
        if changed != 1:
            raise StorageFault("IDEMPOTENCY_STATE_UNAVAILABLE")
