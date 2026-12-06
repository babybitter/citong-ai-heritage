import hashlib
from uuid import UUID, uuid4

from sqlalchemy import text

from citong.modules.authorization.models import ResourceRef
from citong.modules.evidence.repository import (
    bind_observation_snapshot,
    create_snapshot,
    read_snapshot,
)
from citong.modules.evidence.working_images import snapshot_preview, storage_reference
from citong.modules.identity.authentication import AuthError
from citong.modules.inspections.commands import InspectionOperation
from citong.modules.inspections.contexts import clearance, current_points
from citong.modules.inspections.repository import get_execution, json_value, row
from citong.modules.observations.commands import ACTIONS, EvidenceItem, ObservationOperation
from citong.modules.observations.models import AssetReference, Author, ObservationInput
from citong.modules.observations.operations import ObservationPolicy
from citong.modules.observations.repository import (
    create_observation,
    get_revision,
    revise_observation,
)
from citong.modules.storage.core import ContentExpectation, ObjectLocator, StorageFault


class ObservationService:
    def __init__(self, inspections, *, return_reader=None):
        self.inspections = inspections
        self.authorization = inspections.authorization
        self.auth, self.ns, self.schema = inspections.auth, inspections.ns, inspections.schema
        self.return_reader = return_reader
        self.policies = {k: ObservationPolicy(self, k) for k in ACTIONS}
        for kind, policy in self.policies.items():
            self.authorization.command_policies["observation-" + kind] = policy
        inspections.verify_submission = self.verify_submission

    def current(self, connection, decision, execution_id):
        execution = self.inspections.exact_assignee(connection, decision, execution_id)
        if execution["state"] == "cancelled":
            raise AuthError("INSPECTION_STATE_CONFLICT", 409)
        current_points(
            connection, self.inspections, execution["project_id"], execution["points"], active=True
        )
        clearance(connection, self.inspections, self.inspections.proposal(execution))
        self.inspections.valid_deadline(connection, execution)
        return execution

    def supplement_requirements(self, token, project, execution_id, version, *, request_id=None):
        ref = ResourceRef("inspection", execution_id)
        with self.authorization.resources(
            token, project, "task.read", (ref,), request_id=request_id
        ) as (connection, decisions):
            execution = self.inspections.exact_assignee(
                connection, decisions[0], execution_id, assignment_action="observation.supplement"
            )
            if execution["version"] != version or execution["state"] != "needs_supplement":
                raise AuthError("INSPECTION_STATE_CONFLICT", 409)
            receipt = row(
                connection,
                f"SELECT payload->'missing_items' AS items FROM {self.ns}.inspection_supplement_receipts "
                "WHERE project_id=:p AND execution_id=:e AND returned_version=:v",
                {"p": project, "e": execution_id, "v": version},
            )
            if (
                not receipt
                or not isinstance(receipt["items"], list)
                or not 1 <= len(receipt["items"]) <= 20
            ):
                raise AuthError("OBSERVATION_RETURN_INVALID", 409)
            points = {str(p["asset_id"]): str(p["asset_version"]) for p in execution["points"]}
            items = []
            for value in receipt["items"]:
                if not isinstance(value, str) or not value.strip() or len(value) > 500:
                    raise AuthError("OBSERVATION_RETURN_INVALID", 409)
                prefix, separator, detail = value.partition(": ")
                try:
                    point_id = str(UUID(prefix)) if separator else None
                except ValueError:
                    point_id = None
                if point_id and (point_id not in points or not detail.strip()):
                    raise AuthError("OBSERVATION_RETURN_INVALID", 409)
                items.append(
                    {
                        "point_id": point_id,
                        "point_version": points.get(point_id),
                        "requirement": detail if point_id else value,
                    }
                )
            return {
                "project_id": project,
                "execution_id": execution_id,
                "execution_version": str(version),
                "items": items,
            }

    def observation(self, connection, project, identity, *, version=None, lock=False):
        record = row(
            connection,
            f"SELECT o.*,b.execution_id,b.point_id,b.point_version,b.created_at AS bound_at FROM {self.ns}.observations o JOIN {self.ns}.observation_execution_bindings b ON (b.project_id,b.observation_id)=(o.project_id,o.id) WHERE o.project_id=:p AND o.id=:id"
            + (" FOR UPDATE OF o" if lock else ""),
            {"p": project, "id": identity},
        )
        if not record:
            raise AuthError("RESOURCE_UNAVAILABLE", 404)
        revision = get_revision(
            connection,
            schema=self.schema,
            project_id=project,
            entity="observation",
            identity=identity,
            version=version or record["current_version"],
        )
        if not revision:
            raise AuthError("RESOURCE_UNAVAILABLE", 404)
        return {**record, **revision}

    def public(self, connection, record, execution):
        snapshot = (
            read_snapshot(
                connection,
                schema=self.schema,
                project_id=record["project_id"],
                snapshot_id=record["evidence_snapshot_id"],
            )
            if record["evidence_snapshot_id"]
            else None
        )
        files = (
            []
            if snapshot is None
            else [
                {
                    "file_id": str(f["file"]["id"]),
                    "capture_id": str(f["capture"]["id"]),
                    "role": f["role"],
                    "sha256": f["file"]["sha256"],
                    "source_kind": f["file"]["source_kind"],
                    "captured_at": f["capture"]["captured_at"],
                    "capture_time_source": f["capture"]["capture_time_source"],
                    "time_certainty": f["capture"]["time_certainty"],
                }
                for f in snapshot["files"]
                if f["role"] != "preview"
            ]
        )
        return json_value(
            {
                "observation_id": record["observation_id"],
                "code": record["code"],
                "project_id": record["project_id"],
                "execution_id": record["execution_id"],
                "execution_version": str(execution["version"]),
                "execution_state": execution["state"],
                "version": str(record["version"]),
                "point_id": record["asset_id"],
                "point_version": str(record["asset_version"]),
                "description": record["visible_description"],
                "limitations": record["limitations"],
                "observed_at": record["observed_at"],
                "time_certainty": record["time_certainty"],
                "source_kind": record["source_kind"],
                "reason": record["reason"],
                "author_account_id": record["author_account_id"],
                "author_membership_id": record["author_membership_id"],
                "author_authorization_version": str(record["author_authorization_version"]),
                "created_at": record["created_at"],
                "snapshot_id": record["evidence_snapshot_id"],
                "manifest_sha256": snapshot["manifest_sha256"] if snapshot else None,
                "evidence_state": "bound" if snapshot else "unbound",
                "files": files,
                "missing_roles": sorted(
                    {"overall", "context", "detail"} - {f["role"] for f in files}
                ),
            }
        )

    def reusable_contexts(self, connection, execution, observation_id):
        if execution["state"] != "needs_supplement" or observation_id is None:
            return {}
        records = (
            connection.execute(
                text(
                    f"SELECT f.file_id,f.capture_id,u.context_version FROM {self.ns}.inspection_supplement_receipts r JOIN {self.ns}.inspection_submission_items s ON (s.project_id,s.execution_id,s.execution_version)=(r.project_id,r.execution_id,r.submitted_version) JOIN {self.ns}.evidence_snapshot_files f ON (f.project_id,f.snapshot_id)=(s.project_id,s.snapshot_id) JOIN {self.ns}.storage_objects o ON (o.project_id,o.file_id)=(f.project_id,f.file_id) AND o.representation='original' JOIN {self.ns}.upload_intents u ON (u.project_id,u.id)=(o.project_id,o.upload_id) WHERE r.project_id=:p AND r.execution_id=:e AND r.returned_version=:v AND s.observation_id=:o"
                ),
                {
                    "p": execution["project_id"],
                    "e": execution["id"],
                    "v": execution["version"],
                    "o": observation_id,
                },
            )
            .mappings()
            .all()
        )
        return {(r["file_id"], r["capture_id"]): r["context_version"] for r in records}

    def mappings(
        self, connection, execution, decision, items, point_id, point_version, observation_id=None
    ):
        objects = []
        reusable = self.reusable_contexts(connection, execution, observation_id)
        for item in sorted(items, key=lambda f: str(f.file_id)):
            value = row(
                connection,
                f"SELECT o.*,c.asset_id,c.asset_version,c.privacy_state,c.allowed_uses,c.retain_until,u.context_id,u.context_kind,u.context_version,u.account_id,u.actor_subject_id,u.state AS upload_state,f.byte_state FROM {self.ns}.storage_objects o JOIN {self.ns}.upload_intents u ON (u.project_id,u.id)=(o.project_id,o.upload_id) JOIN {self.ns}.evidence_files f ON (f.project_id,f.id)=(o.project_id,o.file_id) JOIN {self.ns}.evidence_captures c ON c.project_id=f.project_id AND c.original_file_id=f.id AND c.id=:capture WHERE o.project_id=:p AND o.file_id=:file AND o.representation='original' FOR SHARE OF o,u,c",
                {"p": execution["project_id"], "capture": item.capture_id, "file": item.file_id},
            )
            now = connection.execute(text("SELECT clock_timestamp()")).scalar_one()
            if not value or (
                value["state"],
                value["upload_state"],
                value["byte_state"],
                value["context_kind"],
                value["context_id"],
                value["context_version"],
                value["account_id"],
                value["actor_subject_id"],
                value["asset_id"],
                value["asset_version"],
            ) != (
                "registered",
                "confirmed",
                "storage_confirmed",
                "inspection",
                execution["id"],
                reusable.get((item.file_id, item.capture_id), execution["version"]),
                decision.principal.account_id,
                decision.principal.actor_subject_id,
                point_id,
                point_version,
            ):
                raise AuthError("OBSERVATION_EVIDENCE_UNAVAILABLE", 409)
            if (
                value["integrity_fault_code"]
                or value["privacy_state"] not in {"reviewed_clear", "redacted"}
                or not {"capture", "store", "review"}.issubset(value["allowed_uses"])
                or value["retain_until"] is None
                or value["retain_until"] <= now
            ):
                raise AuthError("OBSERVATION_EVIDENCE_UNAVAILABLE", 409)
            objects.append(
                {
                    k: value[k]
                    for k in (
                        "project_id",
                        "id",
                        "generation",
                        "sha256",
                        "byte_length",
                        "media_type",
                        "object_version_id",
                    )
                }
            )
        return objects

    def verify_objects(self, objects):
        if not objects:
            return
        store = getattr(self.inspections, "object_store", None)
        if store is None:
            raise AuthError("OBSERVATION_STORAGE_UNAVAILABLE", 503)
        try:
            for obj in objects:
                with store.read_verified(
                    ObjectLocator(obj["project_id"], obj["id"], obj["generation"]),
                    ContentExpectation(obj["sha256"], obj["byte_length"], obj["media_type"]),
                    version_id=obj["object_version_id"],
                ):
                    pass
        except StorageFault:
            raise AuthError("OBSERVATION_EVIDENCE_INTEGRITY", 409) from None

    def snapshot_items(self, connection, project, snapshot, *, previews=None):
        value = read_snapshot(
            connection, schema=self.schema, project_id=project, snapshot_id=snapshot
        )
        if not value:
            raise AuthError("OBSERVATION_EVIDENCE_UNAVAILABLE", 409)
        if previews is not None:
            for member in value["files"]:
                if member["role"] == "preview":
                    previews.append(
                        storage_reference(snapshot_preview(connection, self.ns, project, member))
                    )
        return [
            EvidenceItem(file_id=f["file"]["id"], capture_id=f["capture"]["id"], role=f["role"])
            for f in value["files"]
            if f["role"] != "preview"
        ]

    def supplement_items(self, connection, execution, items):
        previous = (
            connection.execute(
                text(
                    f"SELECT s.point_id,s.observation_id,s.observation_version,r.consumed_at FROM {self.ns}.inspection_supplement_receipts r JOIN {self.ns}.inspection_submission_items s ON (s.project_id,s.execution_id,s.execution_version)=(r.project_id,r.execution_id,r.submitted_version) WHERE r.project_id=:p AND r.execution_id=:e AND r.returned_version=:v"
                ),
                {"p": execution["project_id"], "e": execution["id"], "v": execution["version"]},
            )
            .mappings()
            .all()
        )
        previous = {
            r["point_id"]: (r["observation_id"], r["observation_version"], r["consumed_at"])
            for r in previous
        }
        changed = False
        for item in items:
            record = self.observation(
                connection, execution["project_id"], item.observation_id, lock=True
            )
            if record["execution_id"] != execution["id"] or record["version"] != int(
                item.observation_version
            ):
                raise AuthError("INSPECTION_EVIDENCE_INCOMPLETE", 409)
            old = previous.get(item.point_id)
            if old is None:
                raise AuthError("INSPECTION_EVIDENCE_INCOMPLETE", 409)
            changed |= (
                old[0] == item.observation_id and int(item.observation_version) > old[1]
            ) or (old[0] != item.observation_id and record["bound_at"] >= old[2])
        if not changed:
            raise AuthError("INSPECTION_EVIDENCE_INCOMPLETE", 409)
        return items

    def submission_objects(self, connection, decision, execution, items):
        reuse = {}
        for item in items:
            reuse.update(self.reusable_contexts(connection, execution, item.observation_id))
        self.inspections._submission(connection, decision, execution, items, reuse_contexts=reuse)
        result = []
        points = {p["asset_id"]: p["asset_version"] for p in execution["points"]}
        for item in items:
            result.extend(
                self.mappings(
                    connection,
                    execution,
                    decision,
                    self.snapshot_items(
                        connection, execution["project_id"], item.snapshot_id, previews=result
                    ),
                    item.point_id,
                    points[item.point_id],
                    item.observation_id,
                )
            )
        return result

    def verify_submission(self, token, project, command, key, target_id, request_id):
        request = InspectionOperation.build(command, key, target_id)
        with self.authorization.command(
            token,
            project,
            "inspection-submit",
            ResourceRef("inspection", target_id),
            request,
            request_id=request_id,
        ) as (connection, authorized):
            execution = self.current(connection, authorized.decisions[0], target_id)
            if authorized.lookup.state != "new":
                operation = self.inspections.policies["submit"].operation(
                    connection, authorized.lookup
                )
                execution = {
                    **execution,
                    "version": int(operation["result"]["result"]["version"]) - 1,
                }
            objects = self.submission_objects(
                connection, authorized.decisions[0], execution, command.items
            )
            authorized.recheck()
        self.verify_objects(objects)

    def _objects_for(self, connection, decision, execution, request):
        if request.kind == "bind":
            record = self.observation(
                connection, execution["project_id"], request.target_id, lock=True
            )
            if record["execution_id"] != execution["id"]:
                raise AuthError("RESOURCE_UNAVAILABLE", 404)
            return self.mappings(
                connection,
                execution,
                decision,
                request.command.files,
                record["asset_id"],
                record["asset_version"],
                request.target_id,
            )
        if request.kind == "revise":
            record = self.observation(
                connection, execution["project_id"], request.target_id, lock=True
            )
            if record["execution_id"] != execution["id"]:
                raise AuthError("RESOURCE_UNAVAILABLE", 404)
            if record["evidence_snapshot_id"]:
                return self.mappings(
                    connection,
                    execution,
                    decision,
                    self.snapshot_items(
                        connection, execution["project_id"], record["evidence_snapshot_id"]
                    ),
                    record["asset_id"],
                    record["asset_version"],
                    request.target_id,
                )
        if request.kind == "submit_supplement":
            return self.submission_objects(
                connection,
                decision,
                execution,
                self.supplement_items(connection, execution, request.command.items),
            )
        return []

    def execute(self, token, project, execution_id, command, key, *, target=None, request_id=None):
        request = ObservationOperation.build(command, execution_id, key, target)
        policy, request_id = self.policies[request.kind], request_id or uuid4()
        ref = ResourceRef("inspection", execution_id)
        with self.authorization.command(
            token, project, "observation-" + request.kind, ref, request, request_id=request_id
        ) as (connection, authorized):
            execution = self.current(connection, authorized.decisions[0], execution_id)
            objects = (
                self._objects_for(connection, authorized.decisions[0], execution, request)
                if authorized.lookup.state == "new"
                else []
            )
            authorized.recheck()
        self.verify_objects(objects)
        with self.authorization.command(
            token, project, "observation-" + request.kind, ref, request, request_id=request_id
        ) as (connection, authorized):
            decision = authorized.decisions[0]
            execution = self.current(connection, decision, execution_id)
            policy.ready(connection)
            if authorized.lookup.state != "new":
                old = policy.operation(connection, authorized.lookup)
                if old["request_fingerprint"] != request.fingerprint:
                    raise AuthError("OBSERVATION_IDEMPOTENCY_CONFLICT", 409)
                if old["state"] != "succeeded":
                    raise AuthError("INSPECTION_CONFIGURATION_UNAVAILABLE", 503)
                if request.kind == "request_supplement":
                    from citong.modules.observations.returns import current_return

                    current_return(
                        self,
                        connection,
                        execution,
                        original_version=int(old["result"]["result"]["submitted_version"]),
                        locked_accounts=authorized.locked_accounts,
                    )
                if request.kind == "submit_supplement" and execution["state"] != "submitted":
                    raise AuthError("INSPECTION_STATE_CONFLICT", 409)
                self.event(
                    connection,
                    decision,
                    request,
                    old["id"],
                    request_id,
                    old["result"]["result"],
                    execution,
                    causation=old["committed_event_id"],
                )
                authorized.recheck()
                if request.kind == "request_supplement":
                    from citong.modules.observations.returns import recheck_consumed_return

                    recheck_consumed_return(
                        self,
                        connection,
                        execution,
                        old["result"]["result"],
                        locked_accounts=authorized.locked_accounts,
                    )
                return old["result"]
            if execution["version"] != int(command.expected_execution_version):
                raise AuthError("RESOURCE_VERSION_CONFLICT", 409)
            if self._objects_for(connection, decision, execution, request) != objects:
                raise AuthError("RESOURCE_VERSION_CONFLICT", 409)
            operation = uuid4()
            self.inspections._insert(
                connection,
                "observation_operations",
                {
                    "id": operation,
                    "project_id": project,
                    "account_id": decision.principal.account_id,
                    "actor_subject_id": decision.principal.actor_subject_id,
                    "execution_id": execution_id,
                    "command_kind": request.kind,
                    "target_id": request.target_id,
                    "key_digest": policy.digest(authorized.lookup.scope, request),
                    "request_fingerprint": request.fingerprint,
                },
            )
            before = None
            if request.kind in {"request_supplement", "submit_supplement"}:
                from citong.modules.observations.returns import apply_return, submit_supplement

                result = (
                    apply_return(
                        self,
                        connection,
                        decision,
                        execution,
                        request,
                        locked_accounts=authorized.locked_accounts,
                    )
                    if request.kind == "request_supplement"
                    else submit_supplement(self, connection, decision, execution, request)
                )
            else:
                if execution["state"] not in {"draft", "needs_supplement"}:
                    raise AuthError("INSPECTION_STATE_CONFLICT", 409)
                before, result = self.write_observation(connection, decision, execution, request)
            response = {
                "operation_id": str(operation),
                "state": "succeeded",
                "outcome": "created" if request.kind == "create" else "updated",
                "result": result,
            }
            event = self.event(
                connection,
                decision,
                request,
                operation,
                request_id,
                result,
                execution,
                before=before,
            )
            policy.finish(connection, operation, response, event)
            authorized.recheck()
            self.current(connection, authorized.recheck()[0], execution_id)
            if request.kind == "request_supplement":
                from citong.modules.observations.returns import recheck_consumed_return

                recheck_consumed_return(
                    self, connection, execution, result, locked_accounts=authorized.locked_accounts
                )
            return response

    def write_observation(self, connection, decision, execution, request):
        command, project = request.command, execution["project_id"]
        author = Author(
            decision.principal.account_id,
            decision.project.membership_id,
            decision.project.authorization_version,
        )
        before = None
        if request.kind == "create":
            if (command.point_id, int(command.point_version)) not in {
                (p["asset_id"], p["asset_version"]) for p in execution["points"]
            }:
                raise AuthError("RESOURCE_UNAVAILABLE", 404)
            if row(
                connection,
                f"SELECT id FROM {self.ns}.observations WHERE project_id=:p AND code=:code",
                {"p": project, "code": command.code},
            ):
                raise AuthError("OBSERVATION_CODE_CONFLICT", 409)
            data = ObservationInput(
                AssetReference(command.point_id, int(command.point_version), "point"),
                command.description,
                command.limitations,
                "user_provided",
                "user-authored observation; field source unverified",
                command.observed_at,
                command.time_certainty,
            )
            identity = create_observation(
                connection,
                schema=self.schema,
                project_id=project,
                code=command.code,
                data=data,
                author=author,
                reason=command.reason,
            )
            self.inspections._insert(
                connection,
                "observation_execution_bindings",
                {
                    "project_id": project,
                    "observation_id": identity,
                    "execution_id": execution["id"],
                    "point_id": command.point_id,
                    "point_version": int(command.point_version),
                    "created_by_account_id": author.account_id,
                    "created_by_membership_id": author.membership_id,
                    "created_by_authorization_version": author.authorization_version,
                },
            )
        else:
            identity = request.target_id
            before = self.observation(connection, project, identity, lock=True)
            if before["execution_id"] != execution["id"]:
                raise AuthError("RESOURCE_UNAVAILABLE", 404)
            if before["version"] != int(command.expected_version):
                raise AuthError("RESOURCE_VERSION_CONFLICT", 409)
            if request.kind == "revise":
                data = ObservationInput(
                    AssetReference(before["asset_id"], before["asset_version"], "point"),
                    command.description,
                    command.limitations,
                    before["source_kind"],
                    before["source_reference"],
                    command.observed_at,
                    command.time_certainty,
                )
                version = revise_observation(
                    connection,
                    schema=self.schema,
                    project_id=project,
                    observation_id=identity,
                    expected_version=before["version"],
                    data=data,
                    author=author,
                    reason=command.reason,
                )
                if before["evidence_snapshot_id"]:
                    bind_observation_snapshot(
                        connection,
                        schema=self.schema,
                        project_id=project,
                        observation_id=identity,
                        expected_version=version,
                        snapshot_id=before["evidence_snapshot_id"],
                        author=author,
                        reason=command.reason,
                    )
            else:
                snapshot = create_snapshot(
                    connection,
                    schema=self.schema,
                    project_id=project,
                    author=author,
                    files=[(f.file_id, f.capture_id, f.role) for f in command.files],
                    reason=command.reason,
                )
                bind_observation_snapshot(
                    connection,
                    schema=self.schema,
                    project_id=project,
                    observation_id=identity,
                    expected_version=before["version"],
                    snapshot_id=snapshot,
                    author=author,
                    reason=command.reason,
                )
        return before, self.public(
            connection, self.observation(connection, project, identity), execution
        )

    def event(
        self,
        connection,
        decision,
        request,
        operation,
        request_id,
        result,
        execution,
        *,
        before=None,
        causation=None,
    ):
        identity = uuid4()
        prior = (
            row(
                connection,
                f"SELECT * FROM {self.ns}.observation_command_events WHERE project_id=:p AND event_id=:id",
                {"p": execution["project_id"], "id": causation},
            )
            if causation
            else None
        )
        self.inspections._insert(
            connection,
            "observation_command_events",
            {
                "event_id": identity,
                "project_id": execution["project_id"],
                "operation_id": operation,
                "request_id": request_id,
                "actor_account_id": decision.principal.account_id,
                "actor_subject_id": decision.principal.actor_subject_id,
                "membership_id": decision.project.membership_id,
                "authorization_version": decision.project.authorization_version,
                "event_type": "replayed" if causation else "committed",
                "command_kind": request.kind,
                "execution_id": execution["id"],
                "observation_id": UUID(result["observation_id"])
                if "observation_id" in result
                else None,
                "before_version": prior["before_version"]
                if prior
                else before["version"]
                if before
                else None,
                "after_version": int(result["version"]) if "version" in result else None,
                "execution_before_version": prior["execution_before_version"]
                if prior
                else execution["version"],
                "execution_after_version": int(result["execution_version"]),
                "reason": request.command.reason,
                "key_digest": self.policies[request.kind].digest(
                    type(
                        "Scope",
                        (),
                        {
                            "project_id": execution["project_id"],
                            "account_id": decision.principal.account_id,
                            "actor_subject_id": decision.principal.actor_subject_id,
                        },
                    )(),
                    request,
                ),
                "request_fingerprint": request.fingerprint,
                "causation_event_id": causation,
            },
        )
        return identity

    def read(
        self, token, project, execution_id, *, identity=None, version=None, limit=None, cursor=None
    ):
        with self.authorization.resources(
            token, project, "task.read", (ResourceRef("inspection", execution_id),)
        ) as (connection, decisions):
            execution = get_execution(connection, self.ns, project, execution_id)
            if (
                "PROJECT_MANAGER" not in decisions[0].project.roles
                and execution["assignee_account_id"] != decisions[0].principal.account_id
            ):
                raise AuthError("AUTH_FORBIDDEN", 403)
            if identity:
                record = self.observation(connection, project, identity, version=version)
                if record["execution_id"] != execution_id:
                    raise AuthError("RESOURCE_UNAVAILABLE", 404)
                return self.public(connection, record, execution)
            page_size = 100 if limit is None else limit
            cursor_scope = UUID(
                bytes=hashlib.sha256(
                    b"inspection-observations"
                    + decisions[0].principal.account_id.bytes
                    + project.bytes
                    + execution_id.bytes
                ).digest()[:16]
            )
            after = self.authorization._decode_cursor(cursor, cursor_scope) if cursor else None
            ids = (
                connection.execute(
                    text(
                        f"SELECT observation_id FROM {self.ns}.observation_execution_bindings "
                        "WHERE project_id=:p AND execution_id=:e "
                        + ("AND observation_id>:after " if after is not None else "")
                        + "ORDER BY observation_id LIMIT :take"
                    ),
                    {"p": project, "e": execution_id, "after": after, "take": page_size + 1},
                )
                .scalars()
                .all()
            )
            page = {
                "items": [
                    self.public(connection, self.observation(connection, project, i), execution)
                    for i in ids[:page_size]
                ]
            }
            if limit is not None or cursor is not None:
                page["next_cursor"] = (
                    self.authorization._encode_cursor(ids[page_size - 1], cursor_scope)
                    if len(ids) > page_size
                    else None
                )
            return page

    def diff(self, token, project, execution, identity, left, right):
        old = self.read(token, project, execution, identity=identity, version=left)
        new = self.read(token, project, execution, identity=identity, version=right)
        keys = (
            "description",
            "limitations",
            "observed_at",
            "time_certainty",
            "snapshot_id",
            "manifest_sha256",
            "files",
        )
        return {
            "observation_id": str(identity),
            "from_version": str(left),
            "to_version": str(right),
            "changes": [
                {"field": k, "before": old[k], "after": new[k]} for k in keys if old[k] != new[k]
            ],
        }
