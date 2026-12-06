import secrets
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import timedelta
from uuid import UUID, uuid4

from sqlalchemy import text

from citong.modules.audit.models import AuthorizationReferences, BusinessEvent, ChangeSummary
from citong.modules.audit.repository import append_business_event
from citong.modules.authorization.models import ResourceRef
from citong.modules.authorization.policy import deny
from citong.modules.evidence.repository import (
    create_coordinate_space,
    record_capture,
    register_file,
)
from citong.modules.observations.models import AssetReference, Author
from citong.modules.storage.commands import (
    CancelUpload,
    ConfirmUpload,
    ExactReference,
    InitializeUpload,
    OperationRequest,
    canonical_json,
)
from citong.modules.storage.core import (
    ContentExpectation,
    ObjectLocator,
    StorageFault,
    receive_chunks,
)
from citong.modules.storage.images import derive_png, inspect_image
from citong.modules.storage.ingestion import (
    UNKNOWN_QUALITY,
    UNKNOWN_TIME,
    capture_context_with_time,
    empty_exif_time,
    image_metadata,
    quality_hints,
    time_metadata,
)
from citong.modules.storage.operations import UploadCommandPolicy
from citong.modules.storage.reconciliation import record_integrity_fault


@dataclass(frozen=True)
class ReceiveLease:
    upload_id: UUID
    project_id: UUID
    lease_id: UUID
    generation: int
    version: int
    object_id: UUID
    expectation: ContentExpectation


class UploadService:
    policy_id = "evidence.upload"

    def __init__(self, authorization, *, schema, keys, context_reader, object_store):
        self.authorization = authorization
        self.auth = authorization.auth
        self.schema = schema
        self.policy = UploadCommandPolicy(schema=schema, keys=keys, context_reader=context_reader)
        self.ns = self.policy.ns
        self.reader = context_reader
        self.store = object_store
        if self.policy_id in authorization.command_policies:
            raise StorageFault("UPLOAD_POLICY_ALREADY_REGISTERED")
        authorization.command_policies[self.policy_id] = self.policy

    def _command(self, token, project_id, target, request, request_id):
        return self.authorization.command(
            token, project_id, self.policy_id, target, request, request_id=request_id
        )

    def _transport_request(self, project, upload, verb):
        return OperationRequest(
            verb,
            f"/api/projects/{project}/uploads/{upload}",
            b"{}",
            secrets.token_urlsafe(24),
            "0" * 64,
        )

    @contextmanager
    def _intent(self, token, project, upload, *, request_id, verb="GET"):
        request = self._transport_request(project, upload, verb)
        with self._command(
            token, project, ResourceRef("upload_intent", upload), request, request_id
        ) as (connection, authorized):
            row = self._lock_intent(connection, project, upload)
            context = self._context(connection, authorized.decisions[0], row)
            current = authorized.recheck()[0]
            yield connection, current, row, context

    def _lock_intent(self, connection, project, upload):
        row = (
            connection.execute(
                text(
                    f"SELECT * FROM {self.ns}.upload_intents WHERE project_id=:p AND id=:id FOR UPDATE"
                ),
                {"p": project, "id": upload},
            )
            .mappings()
            .one_or_none()
        )
        if row is None:
            deny("RESOURCE_UNAVAILABLE", 404)
        return row

    def _context(self, connection, decision, intent):
        if decision.resource.ref != ResourceRef(intent["context_kind"], intent["context_id"]):
            deny("RESOURCE_UNAVAILABLE", 404)
        if decision.resource.version != intent["context_version"]:
            deny("RESOURCE_VERSION_CONFLICT", 409)
        asset = ExactReference(
            project_id=intent["project_id"],
            object_kind=intent["asset_kind"],
            object_id=intent["asset_id"],
            version=str(intent["asset_version"]),
        )
        context = self.reader.resolve(
            connection,
            decision,
            asset_ref=asset,
            capture_claim=intent["capture_claim"],
            sha256=intent["expected_sha256"],
        )
        if context.asset != AssetReference(
            intent["asset_id"], intent["asset_version"], intent["asset_kind"]
        ):
            deny("RESOURCE_UNAVAILABLE", 404)
        return context.for_actual_bytes(intent["expected_sha256"], intent["id"])

    def _audit(
        self,
        connection,
        decision,
        operation,
        upload,
        request_id,
        event_type,
        *,
        before=None,
        after=None,
        state_before=None,
        state_after=None,
        original=None,
        count=0,
        failed=False,
    ):
        replay = original is not None
        event = BusinessEvent(
            event_type="request.attempt"
            if failed
            else "idempotency.replayed"
            if replay
            else event_type,
            request_id=request_id,
            correlation_id=request_id,
            project_id=decision.project.id,
            actor_subject_id=decision.principal.actor_subject_id,
            actor_account_id=decision.principal.account_id,
            actor_kind="person",
            action="capture.execute",
            object_kind="upload",
            object_id=upload,
            before_version=str(before) if before is not None else None,
            after_version=str(after) if after is not None else None,
            operation_id=operation["id"],
            causation_event_id=original,
            outcome="failed" if failed else "replayed" if replay else "committed",
            reason_code="STORAGE_UNAVAILABLE"
            if failed
            else "REPLAYED"
            if replay
            else {
                "upload.initialized": "ALLOWED",
                "upload.confirmed": "CONFIRMED",
                "upload.cancelled": "CANCELLED",
                "storage.cleanup.claimed": "CLEANUP_CLAIMED",
                "storage.cleanup.completed": "CLEANUP_COMPLETED",
            }[event_type],
            change_summary=ChangeSummary()
            if replay or failed
            else ChangeSummary(
                changed_fields=("storage_state", "version")
                if event_type.startswith("storage.cleanup.")
                else ("state", "version"),
                from_state=state_before,
                to_state=state_after,
                evidence_count=count,
            ),
            authorization_context_refs=AuthorizationReferences(
                membership_id=decision.project.membership_id,
                authorization_version=str(decision.project.authorization_version),
                policy_version=decision.project.policy_version,
                input_record_ids=decision.input_record_ids,
            ),
            idempotency_key_digest=operation["key_digest"],
            idempotency_key_id=operation["key_id"],
            request_fingerprint=operation["fingerprint"],
            fingerprint_version=operation["canonical_version"],
        )
        return append_business_event(connection, event, schema=self.schema).event_id

    def _existing(self, connection, authorized, operation, request_id):
        if operation["state"] == "in_progress":
            return {
                "operation_id": str(operation["id"]),
                "state": "in_progress",
                "request_id": str(request_id),
            }
        if operation["state"] != "succeeded":
            raise StorageFault("IDEMPOTENCY_STATE_UNAVAILABLE")
        self._audit(
            connection,
            authorized.decisions[0],
            operation,
            operation["result_upload_id"],
            request_id,
            "upload.initialized",
            original=operation["committed_event_id"],
        )
        return {
            "operation_id": str(operation["id"]),
            "result": operation["result"],
            "request_id": str(request_id),
        }

    def initialize(self, token, project, command: InitializeUpload, key, *, request_id):
        if command.context_ref.project_id != project:
            deny("RESOURCE_UNAVAILABLE", 404)
        request = OperationRequest.for_command(
            "POST", f"/api/projects/{project}/uploads", command, key
        )
        target = ResourceRef("upload_collection", command.context_ref.object_id)
        with self._command(token, project, target, request, request_id) as (connection, authorized):
            operation, new = self.policy.resolve_or_claim(connection, authorized, request)
            if not new:
                return self._existing(connection, authorized, operation, request_id)
            decision = authorized.decisions[0]
            if decision.resource.version != int(command.context_ref.version):
                deny("RESOURCE_VERSION_CONFLICT", 409)
            identity = uuid4()
            context = self.reader.resolve(
                connection,
                decision,
                asset_ref=command.asset_ref,
                capture_claim=command.capture_metadata.model_dump(mode="json"),
                sha256=command.expected_sha256,
            )
            if context.asset != AssetReference(
                command.asset_ref.object_id,
                int(command.asset_ref.version),
                command.asset_ref.object_kind,
            ):
                deny("RESOURCE_UNAVAILABLE", 404)
            decision = authorized.recheck()[0]
            now = connection.execute(text("SELECT clock_timestamp()")).scalar_one()
            expires = now + timedelta(hours=24)
            connection.execute(
                text(
                    f"INSERT INTO {self.ns}.upload_intents(id,project_id,account_id,actor_subject_id,context_kind,context_id,context_version,"
                    "asset_id,asset_version,asset_kind,expected_sha256,byte_length,media_type,capture_claim,created_at,expires_at) "
                    "VALUES(:id,:p,:account,:actor,:kind,:context,:cv,:asset,:av,:ak,:sha,:size,:media,CAST(:claim AS jsonb),:now,:expires)"
                ),
                {
                    "id": identity,
                    "p": project,
                    "account": decision.principal.account_id,
                    "actor": decision.principal.actor_subject_id,
                    "kind": command.context_ref.object_kind,
                    "context": command.context_ref.object_id,
                    "cv": int(command.context_ref.version),
                    "asset": context.asset.asset_id,
                    "av": context.asset.version,
                    "ak": context.asset.kind,
                    "sha": command.expected_sha256,
                    "size": command.byte_length,
                    "media": command.media_type,
                    "claim": canonical_json(
                        command.capture_metadata.model_dump(mode="json")
                    ).decode("utf8"),
                    "now": now,
                    "expires": expires,
                },
            )
            result = {
                "upload_id": str(identity),
                "version": "1",
                "state": "initialized",
                "expires_at": expires.isoformat(),
            }
            event = self._audit(
                connection,
                decision,
                operation,
                identity,
                request_id,
                "upload.initialized",
                after=1,
                state_after="initialized",
            )
            self.policy.finish(
                connection, operation["id"], upload_id=identity, result=result, event_id=event
            )
            return {
                "operation_id": str(operation["id"]),
                "result": result,
                "request_id": str(request_id),
            }

    def _reserve(self, connection, row, generation, representation, expectation):
        identity = uuid4()
        connection.execute(
            text(
                f"INSERT INTO {self.ns}.storage_objects(id,project_id,upload_id,generation,representation,sha256,byte_length,media_type) "
                "VALUES(:id,:p,:u,:g,:r,:sha,:size,:media)"
            ),
            {
                "id": identity,
                "p": row["project_id"],
                "u": row["id"],
                "g": generation,
                "r": representation,
                "sha": expectation.sha256,
                "size": expectation.byte_length,
                "media": expectation.media_type,
            },
        )
        return ObjectLocator(row["project_id"], identity, generation)

    def begin_receive(self, token, project, upload, expected_version, *, request_id):
        with self._intent(token, project, upload, request_id=request_id, verb="PUT") as (
            connection,
            _,
            row,
            _,
        ):
            now = connection.execute(text("SELECT clock_timestamp()")).scalar_one()
            if row["expires_at"] <= now:
                raise StorageFault("UPLOAD_EXPIRED")
            if row["version"] != expected_version or row["state"] not in {
                "initialized",
                "recoverable_failure",
            }:
                deny("RESOURCE_VERSION_CONFLICT", 409)
            expectation = ContentExpectation(
                row["expected_sha256"], row["byte_length"], row["media_type"]
            )
            generation, lease_id = row["generation"] + 1, uuid4()
            locator = self._reserve(connection, row, generation, "original", expectation)
            connection.execute(
                text(
                    f"UPDATE {self.ns}.upload_intents SET state='receiving',version=version+1,generation=:g,"
                    "lease_id=:lease,lease_until=:until WHERE id=:id"
                ),
                {
                    "g": generation,
                    "lease": lease_id,
                    "until": now + timedelta(seconds=120),
                    "id": upload,
                },
            )
            return ReceiveLease(
                upload,
                project,
                lease_id,
                generation,
                row["version"] + 1,
                locator.object_id,
                expectation,
            )

    def _lease_valid(self, connection, row, lease):
        now = connection.execute(text("SELECT clock_timestamp()")).scalar_one()
        if (
            row["state"] != "receiving"
            or row["lease_id"] != lease.lease_id
            or row["generation"] != lease.generation
            or row["lease_until"] <= now
            or row["expires_at"] <= now
        ):
            raise StorageFault("UPLOAD_ATTEMPT_FENCED")

    def _write_verify(self, locator, received, expectation):
        try:
            version = self.store.put_new(locator, received, expectation)
        except StorageFault as error:
            if error.code not in {"STORAGE_IO_UNAVAILABLE", "STORAGE_OBJECT_ALREADY_EXISTS"}:
                raise
            version = None
        with self.store.read_verified(locator, expectation, version_id=version):
            pass
        return version

    def stage_received(self, token, lease, received, *, request_id):
        original = ObjectLocator(lease.project_id, lease.object_id, lease.generation)
        info = inspect_image(received, lease.expectation)
        with derive_png(
            received, lease.expectation, spool_directory=self.store.spool_directory
        ) as (normal, normal_exp, normal_info):
            with self._intent(
                token, lease.project_id, lease.upload_id, request_id=request_id, verb="PUT"
            ) as (connection, _, row, _):
                self._lease_valid(connection, row, lease)
                derived = self._reserve(connection, row, lease.generation, "normalized", normal_exp)
            original_version = self._write_verify(original, received, lease.expectation)
            derived_version = self._write_verify(derived, normal, normal_exp)
            with self._intent(
                token, lease.project_id, lease.upload_id, request_id=request_id, verb="PUT"
            ) as (connection, _, row, _):
                self._lease_valid(connection, row, lease)
                for locator, version, details in (
                    (original, original_version, info),
                    (derived, derived_version, normal_info),
                ):
                    receipt = {
                        "decoder": "Pillow",
                        "decoder_version": "13.0.0",
                        "info": details,
                        "generation": str(lease.generation),
                        "verification": "actual-get-sha256-and-full-decode",
                    }
                    changed = connection.execute(
                        text(
                            f"UPDATE {self.ns}.storage_objects SET state='verified',object_version_id=:v,receipt=CAST(:receipt AS jsonb) "
                            "WHERE project_id=:p AND id=:id AND state='reserved'"
                        ),
                        {
                            "p": lease.project_id,
                            "id": locator.object_id,
                            "v": version,
                            "receipt": canonical_json(receipt).decode("utf8"),
                        },
                    ).rowcount
                    if changed != 1:
                        raise StorageFault("UPLOAD_ATTEMPT_FENCED")
                connection.execute(
                    text(
                        f"UPDATE {self.ns}.upload_intents SET state='staged',version=version+1,lease_id=NULL,lease_until=NULL WHERE id=:id"
                    ),
                    {"id": lease.upload_id},
                )
                return {
                    "upload_id": str(lease.upload_id),
                    "version": str(row["version"] + 1),
                    "state": "staged",
                }

    def receive(self, token, project, upload, expected_version, chunks, *, request_id):
        lease = self.begin_receive(token, project, upload, expected_version, request_id=request_id)
        try:
            with receive_chunks(
                chunks, lease.expectation, spool_directory=self.store.spool_directory
            ) as received:
                return self.stage_received(token, lease, received, request_id=request_id)
        except BaseException:
            self.abandon_receive(lease)
            raise

    def abandon_receive(self, lease):
        with self.auth.transaction() as connection:
            connection.execute(
                text(
                    f"UPDATE {self.ns}.upload_intents SET state='recoverable_failure',version=version+1,lease_id=NULL,lease_until=NULL "
                    "WHERE project_id=:p AND id=:id AND state='receiving' AND lease_id=:lease AND generation=:g"
                ),
                {
                    "p": lease.project_id,
                    "id": lease.upload_id,
                    "lease": lease.lease_id,
                    "g": lease.generation,
                },
            )

    def status(self, token, project, upload, *, request_id):
        with self._intent(token, project, upload, request_id=request_id) as (_, _, row, _):
            return {
                "upload_id": str(upload),
                "version": str(row["version"]),
                "state": row["state"],
                "expires_at": row["expires_at"].isoformat(),
            }

    def ingestion(self, token, project, upload, *, request_id):
        request = self._transport_request(project, upload, "GET")
        with self._command(
            token, project, ResourceRef("upload_intent", upload), request, request_id
        ) as (connection, authorized):
            row = self._lock_intent(connection, project, upload)
            context = self._context(connection, authorized.decisions[0], row)
            objects = self._objects(connection, row, lock=False)
            usable = (
                row["state"] in {"staged", "confirmed"}
                and len(objects) == 2
                and {o["representation"] for o in objects} == {"original", "normalized"}
                and all(
                    o["state"] in {"verified", "registered"}
                    and o["receipt"]
                    and not o["integrity_fault_code"]
                    for o in objects
                )
            )
            if row["state"] in {"staged", "confirmed"} and not usable:
                raise StorageFault("STORAGE_INTEGRITY_FAILURE")
            original = normalized = None
            exif_time = empty_exif_time()
            capture_time = dict(UNKNOWN_TIME)
            source_kind = context.source_kind
            recorded = False
            if usable:
                original_obj = next(o for o in objects if o["representation"] == "original")
                original = image_metadata(original_obj)
                normalized = image_metadata(
                    next(o for o in objects if o["representation"] == "normalized")
                )
                info = original_obj["receipt"]["info"]
                exif_time = info.get("exif_time", empty_exif_time())
                capture_time = time_metadata(
                    capture_context_with_time(context, row["capture_claim"], info)
                )
                if row["state"] == "confirmed":
                    persisted = (
                        connection.execute(
                            text(
                                f"SELECT DISTINCT c.captured_at,c.capture_time_source,c.time_certainty,f.source_kind "
                                f"FROM {self.ns}.evidence_captures c JOIN {self.ns}.evidence_files f "
                                "ON (f.project_id,f.id)=(c.project_id,c.original_file_id) "
                                f"JOIN {self.ns}.upload_operations o ON o.project_id=c.project_id "
                                "AND o.result->>'capture_id'=c.id::text "
                                "WHERE c.project_id=:p AND c.original_file_id=:f AND o.result_upload_id=:u "
                                "AND o.state='succeeded' AND o.result->>'state'='confirmed'"
                            ),
                            {"p": project, "f": original_obj["file_id"], "u": upload},
                        )
                        .mappings()
                        .one_or_none()
                    )
                    if persisted is None:
                        raise StorageFault("STORAGE_INTEGRITY_FAILURE")
                    capture_time = {
                        "captured_at": persisted["captured_at"].isoformat()
                        if persisted["captured_at"]
                        else None,
                        "capture_time_source": persisted["capture_time_source"],
                        "time_certainty": persisted["time_certainty"],
                    }
                    source_kind = persisted["source_kind"]
                    recorded = True
            quality = row["capture_claim"].get("quality") or dict(UNKNOWN_QUALITY)
            authorized.recheck()
            return {
                "upload_id": str(upload),
                "version": str(row["version"]),
                "state": row["state"],
                "original": original,
                "normalized": normalized,
                "exif_time": exif_time,
                "capture_time": capture_time,
                "capture_time_recorded": recorded,
                "source_kind": source_kind,
                "quality": quality,
                "quality_source": "manual_input",
                "hints": quality_hints(quality, capture_time, exif_time, source_kind),
                "coordinate_convention": "upright-normalized-0-1",
                "transform_version": "exif-boundary-v1",
                "diagnosis": "not_performed",
                "measurement_scope": "pixels_or_relative_only",
            }

    def _objects(self, connection, row, *, lock=True):
        return (
            connection.execute(
                text(
                    f"SELECT * FROM {self.ns}.storage_objects WHERE project_id=:p AND upload_id=:u AND generation=:g "
                    "ORDER BY representation" + (" FOR UPDATE" if lock else "")
                ),
                {"p": row["project_id"], "u": row["id"], "g": row["generation"]},
            )
            .mappings()
            .all()
        )

    def _confirmable(self, connection, row, command, objects):
        if row["version"] != int(command.expected_upload_version) or row["state"] != "staged":
            deny("RESOURCE_VERSION_CONFLICT", 409)
        if row["expires_at"] <= connection.execute(text("SELECT clock_timestamp()")).scalar_one():
            raise StorageFault("UPLOAD_EXPIRED")
        if (row["expected_sha256"], row["byte_length"]) != (
            command.expected_sha256,
            command.byte_length,
        ):
            raise StorageFault("UPLOAD_EXPECTATION_INVALID")
        if (
            len(objects) != 2
            or {r["representation"] for r in objects} != {"original", "normalized"}
            or any(
                r["state"] != "verified" or not r["receipt"] or r["integrity_fault_code"]
                for r in objects
            )
        ):
            raise StorageFault("UPLOAD_NOT_VERIFIED")

    def confirm(self, token, project, upload, command: ConfirmUpload, key, *, request_id):
        request = OperationRequest.for_command(
            "POST", f"/api/projects/{project}/uploads/{upload}/confirm", command, key
        )
        target = ResourceRef("upload_intent", upload)
        with self._command(token, project, target, request, request_id) as (connection, authorized):
            if authorized.lookup.operation_id:
                operation, _ = self.policy.resolve_or_claim(connection, authorized, request)
                return self._existing(connection, authorized, operation, request_id)
            row = self._lock_intent(connection, project, upload)
            self._context(connection, authorized.decisions[0], row)
            objects = self._objects(connection, row)
            authorized.recheck()
            self._confirmable(connection, row, command, objects)
            expected_objects = {
                o["id"]: (o["generation"], o["sha256"], o["byte_length"], o["object_version_id"])
                for o in objects
            }
        for obj in objects:
            locator = ObjectLocator(project, obj["id"], obj["generation"])
            expectation = ContentExpectation(obj["sha256"], obj["byte_length"], obj["media_type"])
            try:
                with self.store.read_verified(
                    locator, expectation, version_id=obj["object_version_id"]
                ) as verified:
                    inspect_image(verified, expectation)
            except StorageFault as error:
                record_integrity_fault(
                    self.auth.engine,
                    schema=self.schema,
                    object_id=obj["id"],
                    project_id=project,
                    code=error.code,
                )
                raise
        with self._command(token, project, target, request, request_id) as (connection, authorized):
            operation, new = self.policy.resolve_or_claim(connection, authorized, request)
            if not new:
                return self._existing(connection, authorized, operation, request_id)
            row = self._lock_intent(connection, project, upload)
            context = self._context(connection, authorized.decisions[0], row)
            objects = self._objects(connection, row)
            decision = authorized.recheck()[0]
            self._confirmable(connection, row, command, objects)
            if expected_objects != {
                o["id"]: (o["generation"], o["sha256"], o["byte_length"], o["object_version_id"])
                for o in objects
            }:
                raise StorageFault("UPLOAD_ATTEMPT_FENCED")
            author = Author(
                decision.principal.account_id,
                decision.project.membership_id,
                decision.project.authorization_version,
            )
            now = connection.execute(text("SELECT clock_timestamp()")).scalar_one()
            files = {}
            original_info = next(o for o in objects if o["representation"] == "original")[
                "receipt"
            ]["info"]
            context = capture_context_with_time(context, row["capture_claim"], original_info)
            for representation in ("original", "normalized"):
                obj = next(o for o in objects if o["representation"] == representation)
                info = obj["receipt"]["info"]
                dimensions = info if representation == "original" else info["derived"]
                metadata = {
                    "file_kind": "original" if representation == "original" else "derived",
                    "sha256": obj["sha256"],
                    "byte_length": obj["byte_length"],
                    "media_type": obj["media_type"],
                    "width": dimensions["width"],
                    "height": dimensions["height"],
                    "exif_orientation": dimensions["exif_orientation"],
                    "source_kind": context.source_kind,
                    "source_reference": context.source_reference,
                    "byte_state": "storage_confirmed",
                    "verification_reference": f"storage-object:{obj['id']}:generation:{obj['generation']}",
                    "storage_reference": f"storage-object:{obj['id']}",
                    "uploaded_at": now,
                    "uploaded_time_source": "server_confirmed",
                    "transform_kind": "none"
                    if representation == "original"
                    else "normalize_orientation",
                    "transform_version": None
                    if representation == "original"
                    else "exif-boundary-v1",
                    "transform_parameters": {}
                    if representation == "original"
                    else {"decoder": "Pillow13.0.0", "metadata_stripped": True},
                }
                file_id = register_file(
                    connection,
                    schema=self.schema,
                    project_id=project,
                    author=author,
                    metadata=metadata,
                    inputs=()
                    if representation == "original"
                    else ((files["original"], "original"),),
                )
                files[representation] = file_id
                changed = connection.execute(
                    text(
                        f"UPDATE {self.ns}.storage_objects SET state='registered',file_id=:f WHERE id=:id AND state='verified'"
                    ),
                    {"f": file_id, "id": obj["id"]},
                ).rowcount
                if changed != 1:
                    raise StorageFault("UPLOAD_ATTEMPT_FENCED")
            capture = record_capture(
                connection,
                schema=self.schema,
                project_id=project,
                author=author,
                original_file_id=files["original"],
                asset=context.asset,
                context_reference=context.context_reference,
                privacy_state=context.privacy_state,
                privacy_reference=context.privacy_reference,
                allowed_uses=context.allowed_uses,
                authorization_reference=context.authorization_reference,
                retention_basis=context.retention_basis,
                limitations=context.limitations,
                captured_at=context.captured_at,
                capture_time_source=context.capture_time_source,
                time_certainty=context.time_certainty,
                retain_until=context.retain_until,
            )
            create_coordinate_space(
                connection,
                schema=self.schema,
                project_id=project,
                working_image_id=files["normalized"],
                original_file_id=files["original"],
            )
            version = row["version"] + 1
            connection.execute(
                text(
                    f"UPDATE {self.ns}.upload_intents SET state='confirmed',version=version+1 WHERE id=:id"
                ),
                {"id": upload},
            )
            result = {
                "upload_id": str(upload),
                "version": str(version),
                "state": "confirmed",
                "file_id": str(files["original"]),
                "capture_id": str(capture),
                "file_sha256": row["expected_sha256"],
                "byte_length": row["byte_length"],
                "byte_state": "storage_confirmed",
                "observation_binding": "not_performed",
            }
            event = self._audit(
                connection,
                decision,
                operation,
                upload,
                request_id,
                "upload.confirmed",
                before=row["version"],
                after=version,
                state_before="staged",
                state_after="confirmed",
                count=2,
            )
            self.policy.finish(
                connection, operation["id"], upload_id=upload, result=result, event_id=event
            )
            return {
                "operation_id": str(operation["id"]),
                "result": result,
                "request_id": str(request_id),
            }

    def cancel(self, token, project, upload, command: CancelUpload, key, *, request_id):
        request = OperationRequest.for_command(
            "POST", f"/api/projects/{project}/uploads/{upload}/cancel", command, key
        )
        with self._command(
            token, project, ResourceRef("upload_intent", upload), request, request_id
        ) as (connection, authorized):
            operation, new = self.policy.resolve_or_claim(connection, authorized, request)
            if not new:
                return self._existing(connection, authorized, operation, request_id)
            row = self._lock_intent(connection, project, upload)
            self._context(connection, authorized.decisions[0], row)
            decision = authorized.recheck()[0]
            if row["version"] != int(command.expected_upload_version) or row["state"] in {
                "confirmed",
                "cancelled",
                "expired",
                "rejected",
            }:
                deny("RESOURCE_VERSION_CONFLICT", 409)
            version = row["version"] + 1
            connection.execute(
                text(
                    f"UPDATE {self.ns}.upload_intents SET state='cancelled',version=version+1,lease_id=NULL,lease_until=NULL WHERE id=:id"
                ),
                {"id": upload},
            )
            result = {"upload_id": str(upload), "version": str(version), "state": "cancelled"}
            event = self._audit(
                connection,
                decision,
                operation,
                upload,
                request_id,
                "upload.cancelled",
                before=row["version"],
                after=version,
                state_before=row["state"],
                state_after="cancelled",
            )
            self.policy.finish(
                connection, operation["id"], upload_id=upload, result=result, event_id=event
            )
            return {
                "operation_id": str(operation["id"]),
                "result": result,
                "request_id": str(request_id),
            }

    def cleanup(self, token, project, upload, command: CancelUpload, key, *, request_id):
        request = OperationRequest.for_command(
            "POST", f"/api/projects/{project}/uploads/{upload}/cleanup", command, key
        )
        target = ResourceRef("upload_intent", upload)
        with self._command(token, project, target, request, request_id) as (connection, authorized):
            operation, new = self.policy.resolve_or_claim(connection, authorized, request)
            if not new and operation["state"] == "succeeded":
                return self._existing(connection, authorized, operation, request_id)
            row = self._lock_intent(connection, project, upload)
            self._context(connection, authorized.decisions[0], row)
            objects = (
                connection.execute(
                    text(
                        f"SELECT * FROM {self.ns}.storage_objects WHERE project_id=:p AND upload_id=:u ORDER BY id FOR UPDATE"
                    ),
                    {"p": project, "u": upload},
                )
                .mappings()
                .all()
            )
            decision = authorized.recheck()[0]
            now = connection.execute(text("SELECT clock_timestamp()")).scalar_one()
            if (
                row["state"] == "confirmed"
                or row["hold"]
                or any(o["hold"] or o["file_id"] for o in objects)
            ):
                raise StorageFault("STORAGE_RETAINED_OBJECT")
            if row["lease_id"] is not None and row["lease_until"] > now:
                raise StorageFault("UPLOAD_ATTEMPT_ACTIVE")
            if new:
                if row["version"] != int(command.expected_upload_version):
                    deny("RESOURCE_VERSION_CONFLICT", 409)
                if (
                    row["state"] not in {"cancelled", "expired", "recoverable_failure", "rejected"}
                    and row["expires_at"] > now
                ):
                    raise StorageFault("STORAGE_CLEANUP_NOT_DUE")
                if any(o["state"] == "cleanup_claimed" for o in objects):
                    raise StorageFault("STORAGE_CLEANUP_IN_PROGRESS")
                state = (
                    row["state"]
                    if row["state"] in {"cancelled", "expired", "rejected"}
                    else "recoverable_failure"
                )
                version = row["version"] + 1
                connection.execute(
                    text(
                        f"UPDATE {self.ns}.upload_intents SET state=:state,version=version+1,lease_id=NULL,lease_until=NULL WHERE id=:id"
                    ),
                    {"state": state, "id": upload},
                )
                connection.execute(
                    text(
                        f"UPDATE {self.ns}.storage_objects SET state='cleanup_claimed',cleanup_id=:claim WHERE project_id=:p AND upload_id=:u AND file_id IS NULL AND hold=false"
                    ),
                    {"p": project, "u": upload, "claim": operation["id"]},
                )
                connection.execute(
                    text(
                        f"UPDATE {self.ns}.upload_operations SET result_upload_id=:u WHERE id=:id"
                    ),
                    {"u": upload, "id": operation["id"]},
                )
                self._audit(
                    connection,
                    decision,
                    operation,
                    upload,
                    request_id,
                    "storage.cleanup.claimed",
                    before=row["version"],
                    after=version,
                    state_before=row["state"],
                    state_after=state,
                )
            else:
                if operation["state"] != "in_progress" or any(
                    o["cleanup_id"] != operation["id"] for o in objects
                ):
                    raise StorageFault("IDEMPOTENCY_STATE_UNAVAILABLE")
        try:
            for obj in objects:
                self.store.delete_claimed(
                    ObjectLocator(project, obj["id"], obj["generation"]),
                    ContentExpectation(obj["sha256"], obj["byte_length"], obj["media_type"]),
                    version_id=obj["object_version_id"],
                )
        except StorageFault:
            with self._command(token, project, target, request, request_id) as (
                connection,
                authorized,
            ):
                operation, new = self.policy.resolve_or_claim(connection, authorized, request)
                if not new:
                    self._audit(
                        connection,
                        authorized.recheck()[0],
                        operation,
                        upload,
                        request_id,
                        "storage.cleanup.claimed",
                        failed=True,
                    )
            raise
        with self._command(token, project, target, request, request_id) as (connection, authorized):
            operation, new = self.policy.resolve_or_claim(connection, authorized, request)
            if new:
                raise StorageFault("IDEMPOTENCY_STATE_UNAVAILABLE")
            if operation["state"] == "succeeded":
                return self._existing(connection, authorized, operation, request_id)
            row = self._lock_intent(connection, project, upload)
            self._context(connection, authorized.decisions[0], row)
            current = (
                connection.execute(
                    text(
                        f"SELECT * FROM {self.ns}.storage_objects WHERE project_id=:p AND upload_id=:u ORDER BY id FOR UPDATE"
                    ),
                    {"p": project, "u": upload},
                )
                .mappings()
                .all()
            )
            decision = authorized.recheck()[0]
            if (
                {o["id"] for o in current} != {o["id"] for o in objects}
                or any(
                    o["cleanup_id"] != operation["id"]
                    or o["state"] != "cleanup_claimed"
                    or o["file_id"]
                    or o["hold"]
                    for o in current
                )
                or row["hold"]
            ):
                raise StorageFault("UPLOAD_ATTEMPT_FENCED")
            connection.execute(
                text(
                    f"UPDATE {self.ns}.storage_objects SET state='deleted' WHERE project_id=:p AND upload_id=:u AND cleanup_id=:id"
                ),
                {"p": project, "u": upload, "id": operation["id"]},
            )
            version = row["version"] + 1
            connection.execute(
                text(f"UPDATE {self.ns}.upload_intents SET version=version+1 WHERE id=:id"),
                {"id": upload},
            )
            result = {
                "upload_id": str(upload),
                "version": str(version),
                "state": row["state"],
                "cleanup_state": "completed",
                "object_count": len(objects),
            }
            event = self._audit(
                connection,
                decision,
                operation,
                upload,
                request_id,
                "storage.cleanup.completed",
                before=row["version"],
                after=version,
                state_before=row["state"],
                state_after=row["state"],
            )
            self.policy.finish(
                connection, operation["id"], upload_id=upload, result=result, event_id=event
            )
            return {
                "operation_id": str(operation["id"]),
                "result": result,
                "request_id": str(request_id),
            }
