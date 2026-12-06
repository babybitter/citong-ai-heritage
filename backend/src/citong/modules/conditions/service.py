import hashlib
import json
from uuid import UUID, uuid4

from sqlalchemy import text
from sqlalchemy.exc import IntegrityError, OperationalError

from citong.modules.authorization.models import ResourceRef
from citong.modules.conditions import data
from citong.modules.conditions.authority import current_authority, record_json
from citong.modules.conditions.commands import ACTIONS, MAX_READABLE_ACTIVE_LINKS, Operation
from citong.modules.conditions.operations import Policy
from citong.modules.identity.authentication import AuthError
from citong.modules.inspections.repository import row
from citong.modules.observations import repository
from citong.modules.observations.models import (
    AssetReference,
    Author,
    TargetCondition,
    VersionConflict,
)


class ConditionService:
    def __init__(self, observations, *, authority_reader=None):
        self.observations, self.inspections = observations, observations.inspections
        self.authorization = observations.authorization
        self.auth, self.ns, self.schema = observations.auth, observations.ns, observations.schema
        self.authority_reader = authority_reader
        self.policies = {kind: Policy(self, kind) for kind in ACTIONS}
        for kind, policy in self.policies.items():
            self.authorization.command_policies["condition-" + kind] = policy
        self.authorization.adapters["condition_scope"] = data.ScopeAdapter(self)

    def insert(self, connection, table, values, *, json_fields=()):
        names = list(values)
        connection.execute(
            text(
                f"INSERT INTO {self.ns}.{table} ({','.join(names)}) VALUES ({','.join('CAST(:' + n + ' AS jsonb)' if n in json_fields else ':' + n for n in names)})"
            ),
            {
                k: json.dumps(v, ensure_ascii=False) if k in json_fields else v
                for k, v in values.items()
            },
        )

    def _receipt(self, connection, operation, project):
        value = row(
            connection,
            f"SELECT * FROM {self.ns}.condition_authority_receipts WHERE project_id=:p AND operation_id=:id",
            {"p": project, "id": operation},
        )
        if not value:
            raise AuthError("CONDITION_CONFIGURATION_UNAVAILABLE", 503)
        return value

    def _receipt_payload(self, connection, proposed, record):
        payload = {"proposal": proposed, "authority_record": record_json(record)}
        read_signed = getattr(self.authority_reader, "signed_proposal", None)
        if read_signed is None:
            return payload
        fits = connection.execute(
            text("SELECT octet_length(CAST(:record AS jsonb)::text) <= 262144"),
            {"record": json.dumps(payload, ensure_ascii=False)},
        ).scalar_one()
        if fits:
            return payload
        if (
            read_signed(
                connection,
                record.project_id,
                record.decision_id,
                record.decision_version,
                record.proposal_fingerprint,
            )
            != proposed
        ):
            raise AuthError("CONDITION_AUTHORITY_INVALID", 409)
        payload["proposal_source"] = "expert_review_decision"
        payload["proposal"] = {
            **{
                key: proposed[key]
                for key in (
                    "project_id",
                    "component_id",
                    "command_kind",
                    "request_fingerprint",
                    "fingerprint",
                    "author_actor_ids",
                )
            },
            "conditions": [
                {"id": item["id"], "version": item["version"]} for item in proposed["conditions"]
            ],
            "links": [
                {"link_id": item["link_id"], "version": item["version"]}
                for item in proposed["links"]
            ],
            "observations": [
                {"observation_id": item["observation_id"], "version": item["version"]}
                for item in proposed["observations"]
            ],
            "candidates": [{"id": item["id"]} for item in proposed["candidates"]],
        }
        return payload

    def _replay_material(self, connection, old, request):
        if old["request_fingerprint"] != request.fingerprint:
            raise AuthError("CONDITION_IDEMPOTENCY_CONFLICT", 409)
        if old["state"] != "succeeded":
            raise AuthError("CONDITION_CONFIGURATION_UNAVAILABLE", 503)
        if request.kind in {"candidate", "create"}:
            return None, []
        receipt = self._receipt(connection, old["id"], old["project_id"])
        proposal = receipt["payload"]["proposal"]
        if receipt["payload"].get("proposal_source") == "expert_review_decision":
            read_signed = getattr(self.authority_reader, "signed_proposal", None)
            if read_signed is None:
                raise AuthError("CONDITION_AUTHORITY_UNAVAILABLE", 503)
            proposal = read_signed(
                connection,
                old["project_id"],
                receipt["decision_id"],
                receipt["decision_version"],
                receipt["proposal_fingerprint"],
            )
            if not proposal or proposal["request_fingerprint"] != old["request_fingerprint"]:
                raise AuthError("CONDITION_AUTHORITY_INVALID", 409)
        objects = []
        for candidate in proposal["candidates"]:
            current_candidate = row(
                connection,
                f"SELECT * FROM {self.ns}.observation_candidates WHERE project_id=:p AND id=:id",
                {"p": old["project_id"], "id": UUID(candidate["id"])},
            )
            if not current_candidate:
                raise AuthError("RESOURCE_UNAVAILABLE", 404)
            obs, files = data.evidence(self, connection, old["project_id"], current_candidate)
            obs.update(
                data.point_scope(
                    self,
                    connection,
                    old["project_id"],
                    obs["point_id"],
                    obs["point_version"],
                    request.command.component_id,
                )
            )
            if data.public(obs) not in proposal["observations"]:
                raise AuthError("CONDITION_AUTHORITY_INVALID", 409)
            objects.extend(files)
        if data.public(objects) != proposal["objects"]:
            raise AuthError("CONDITION_EVIDENCE_UNAVAILABLE", 409)
        return proposal, objects

    def execute(
        self, token, project, command, key, *, target=None, execution=None, request_id=None
    ):
        request = Operation.build(command, key, target, execution)
        policy = self.policies[request.kind]
        request_id = request_id or uuid4()
        ref = (
            ResourceRef("inspection", execution)
            if request.kind == "candidate"
            else ResourceRef("condition_scope", command.component_id)
        )
        try:
            verified = None
            if request.kind not in {"candidate", "create"}:
                with self.authorization.command(
                    token, project, "condition-" + request.kind, ref, request, request_id=request_id
                ) as (connection, auth):
                    if self.authority_reader is None:
                        raise AuthError("CONDITION_AUTHORITY_UNAVAILABLE", 503)
                    prepared, objects = (
                        data.proposal(self, connection, project, request)
                        if auth.lookup.state == "new"
                        else self._replay_material(
                            connection, policy.operation(connection, auth.lookup), request
                        )
                    )
                    auth.recheck()
                self.observations.verify_objects(objects)
                verified = prepared["fingerprint"]
            with self.authorization.command(
                token, project, "condition-" + request.kind, ref, request, request_id=request_id
            ) as (connection, auth):
                decision = auth.decisions[0]
                policy.ready(connection)
                if auth.lookup.state != "new":
                    old = policy.operation(connection, auth.lookup)
                    proposed, _ = self._replay_material(connection, old, request)
                    if proposed:
                        actual = current_authority(
                            self,
                            connection,
                            proposed,
                            verified_fingerprint=verified,
                            locked_accounts=auth.locked_accounts,
                        )
                        if (
                            record_json(actual)
                            != self._receipt(connection, old["id"], project)["payload"][
                                "authority_record"
                            ]
                        ):
                            raise AuthError("CONDITION_AUTHORITY_INVALID", 409)
                    self.event(
                        connection,
                        decision,
                        request,
                        old["id"],
                        request_id,
                        old["result"]["result"],
                        causation=old["committed_event_id"],
                    )
                    auth.recheck()
                    if (
                        proposed
                        and current_authority(
                            self,
                            connection,
                            proposed,
                            verified_fingerprint=verified,
                            locked_accounts=auth.locked_accounts,
                        )
                        != actual
                    ):
                        raise AuthError("CONDITION_AUTHORITY_INVALID", 409)
                    return old["result"]
                scope = data.component(
                    self, connection, project, command.component_id, command.component_version
                )
                proposed = record = None
                if request.kind not in {"candidate", "create"}:
                    proposed, _ = data.proposal(self, connection, project, request)
                    record = current_authority(
                        self,
                        connection,
                        proposed,
                        verified_fingerprint=verified,
                        locked_accounts=auth.locked_accounts,
                    )
                operation = uuid4()
                self.insert(
                    connection,
                    "condition_operations",
                    {
                        "id": operation,
                        "project_id": project,
                        "component_id": scope.asset_id,
                        "account_id": decision.principal.account_id,
                        "actor_subject_id": decision.principal.actor_subject_id,
                        "command_kind": request.kind,
                        "target_id": target,
                        "key_digest": policy.digest(auth.lookup.scope, request),
                        "request_fingerprint": request.fingerprint,
                    },
                )
                result = self.apply(connection, decision, request, scope)
                if record:
                    receipt = uuid4()
                    self.insert(
                        connection,
                        "condition_authority_receipts",
                        {
                            "id": receipt,
                            "project_id": project,
                            "operation_id": operation,
                            "decision_id": record.decision_id,
                            "decision_version": record.decision_version,
                            "expert_account_id": record.expert_account_id,
                            "expert_actor_id": record.expert_actor_id,
                            "review_assignment_id": record.review_assignment_id,
                            "professional_scope": record.professional_scope,
                            "source_reference": record.source_reference,
                            "authority_reason": record.authority_reason,
                            "valid_from": record.valid_from,
                            "valid_until": record.valid_until,
                            "proposal_fingerprint": proposed["fingerprint"],
                            "payload": self._receipt_payload(connection, proposed, record),
                        },
                        json_fields=("payload",),
                    )
                    result["authority_receipt_id"] = str(receipt)
                response = {"operation_id": str(operation), "state": "succeeded", "result": result}
                event = self.event(connection, decision, request, operation, request_id, result)
                policy.finish(connection, operation, response, event)
                auth.recheck()
                if record:
                    if (
                        current_authority(
                            self,
                            connection,
                            proposed,
                            verified_fingerprint=verified,
                            locked_accounts=auth.locked_accounts,
                        )
                        != record
                    ):
                        raise AuthError("CONDITION_AUTHORITY_INVALID", 409)
                    for candidate in proposed["candidates"]:
                        data.evidence(
                            self,
                            connection,
                            project,
                            {
                                **candidate,
                                "observation_id": UUID(candidate["observation_id"]),
                                "observation_version": int(candidate["observation_version"]),
                            },
                        )
                    auth.recheck()
                return response
        except VersionConflict:
            raise AuthError("RESOURCE_VERSION_CONFLICT", 409) from None
        except (IntegrityError, OperationalError) as exc:
            code = getattr(exc.orig, "sqlstate", None)
            if code in {"23505", "23503", "23514", "40001", "40P01", "55P03"}:
                raise AuthError("CONDITION_STATE_CONFLICT", 409) from None
            raise

    def apply(self, connection, decision, request, scope):
        c, project = request.command, decision.project.id
        author = Author(
            decision.principal.account_id,
            decision.project.membership_id,
            decision.project.authorization_version,
        )
        args = {"schema": self.schema, "project_id": project, "author": author, "reason": c.reason}
        result = {"project_id": str(project), "component_id": str(scope.asset_id)}
        if request.kind == "candidate":
            execution = self.observations.current(connection, decision, request.execution_id)
            obs = self.observations.observation(connection, project, request.target_id, lock=True)
            if (
                execution["version"] != int(c.expected_execution_version)
                or obs["execution_id"] != execution["id"]
                or obs["version"] != int(c.observation_version)
                or execution["state"] not in {"draft", "needs_supplement"}
            ):
                raise AuthError("RESOURCE_VERSION_CONFLICT", 409)
            data.point_scope(
                self, connection, project, obs["point_id"], obs["point_version"], scope.asset_id
            )
            identity = repository.add_candidate(
                connection,
                **args,
                observation_id=obs["id"],
                observation_version=obs["version"],
                key=c.candidate_key,
                label_hint=c.label_hint,
            )
            return {
                **result,
                "candidate_id": str(identity),
                "observation_id": str(obs["id"]),
                "observation_version": str(obs["version"]),
            }
        asset = AssetReference(scope.asset_id, scope.version, "component")
        if request.kind == "create":
            identity = repository.create_condition(
                connection, **args, code=c.code, title=c.title, asset=asset
            )
            item = data.condition(self, connection, project, identity)
            return {
                **result,
                "condition_id": str(identity),
                "version": "1",
                "event_id": str(item["event_id"]),
            }
        versions = {r.condition_id: int(r.version) for r in c.conditions}
        if request.kind == "link":
            identity = repository.associate(
                connection,
                **args,
                candidate_id=c.candidate_id,
                condition_id=c.condition_id,
                condition_version=versions[c.condition_id],
                scope_basis=c.scope_basis,
            )
            event = row(
                connection,
                f"SELECT v.event_id FROM {self.ns}.candidate_condition_links l JOIN {self.ns}.candidate_condition_link_versions v ON (v.project_id,v.link_id,v.version)=(l.project_id,l.id,l.current_version) WHERE l.project_id=:p AND l.id=:id",
                {"p": project, "id": identity},
            )["event_id"]
        elif request.kind == "unlink":
            event = repository.unlink(
                connection,
                **args,
                link_id=request.target_id,
                expected_version=int(c.expected_link_version),
                scope_basis=c.scope_basis,
            )
        elif request.kind == "correct":
            event, _ = repository.correct_association(
                connection,
                **args,
                link_id=request.target_id,
                expected_version=int(c.expected_link_version),
                target_condition_id=c.target_condition_id,
                target_condition_version=versions[c.target_condition_id],
                scope_basis=c.scope_basis,
            )
        else:
            event, _ = repository.restructure(
                connection,
                **args,
                kind=request.kind,
                source_versions=versions,
                targets=tuple(
                    TargetCondition(t.code, t.title, asset, tuple(t.candidate_ids), c.scope_basis)
                    for t in c.targets
                ),
            )
        value = repository.read_event(
            connection, schema=self.schema, project_id=project, event_id=event
        )
        return {
            **result,
            "event_id": str(event),
            "condition_versions": [
                {"condition_id": str(r["condition_id"]), "version": str(r["version"])}
                for r in value["condition_changes"]
            ],
            "link_versions": [
                {"link_id": str(r["link_id"]), "version": str(r["version"])}
                for r in value["association_changes"]
            ],
            "participants": [
                {
                    "condition_id": str(r["condition_id"]),
                    "role": r["participant_role"],
                    "before_version": str(r["before_version"])
                    if r["before_version"] is not None
                    else None,
                    "after_version": str(r["after_version"]),
                }
                for r in value["participants"]
            ],
        }

    def event(
        self, connection, decision, request, operation, request_id, result, *, causation=None
    ):
        identity = uuid4()
        self.insert(
            connection,
            "condition_command_events",
            {
                "event_id": identity,
                "project_id": decision.project.id,
                "operation_id": operation,
                "request_id": request_id,
                "actor_account_id": decision.principal.account_id,
                "actor_subject_id": decision.principal.actor_subject_id,
                "membership_id": decision.project.membership_id,
                "authorization_version": decision.project.authorization_version,
                "command_kind": request.kind,
                "event_type": "replayed" if causation else "committed",
                "reason": request.command.reason,
                "key_digest": self.policies[request.kind].digest(
                    type(
                        "Scope",
                        (),
                        {
                            "project_id": decision.project.id,
                            "account_id": decision.principal.account_id,
                            "actor_subject_id": decision.principal.actor_subject_id,
                        },
                    )(),
                    request,
                ),
                "request_fingerprint": request.fingerprint,
                "causation_event_id": causation,
                "payload": {"result": result},
            },
            json_fields=("payload",),
        )
        return identity

    def locate(self, project, kind, identity):
        with self.auth.engine.connect() as connection:
            if kind == "condition":
                value = row(
                    connection,
                    f"SELECT asset_id AS id FROM {self.ns}.conditions WHERE project_id=:p AND id=:id",
                    {"p": project, "id": identity},
                )
            elif kind == "link":
                value = row(
                    connection,
                    f"SELECT c.asset_id AS id FROM {self.ns}.conditions c JOIN {self.ns}.candidate_condition_links l ON (l.project_id,l.condition_id)=(c.project_id,c.id) WHERE l.project_id=:p AND l.id=:id",
                    {"p": project, "id": identity},
                )
            else:
                roots = data.all_rows(
                    connection,
                    f"WITH refs AS (SELECT condition_id FROM {self.ns}.condition_versions WHERE project_id=:p AND event_id=:id UNION SELECT condition_id FROM {self.ns}.candidate_condition_link_versions WHERE project_id=:p AND event_id=:id UNION SELECT condition_id FROM {self.ns}.condition_lineage_participants WHERE project_id=:p AND event_id=:id) SELECT DISTINCT c.asset_id AS id,c.asset_kind FROM refs r JOIN {self.ns}.conditions c ON c.project_id=:p AND c.id=r.condition_id",
                    {"p": project, "id": identity},
                )
                value = (
                    roots[0] if len(roots) == 1 and roots[0]["asset_kind"] == "component" else None
                )
            if not value:
                raise AuthError("RESOURCE_UNAVAILABLE", 404)
            return value["id"]

    def read(self, token, project, kind, identity, version=None):
        component_id = self.locate(project, kind, identity)
        with self.authorization.resources(
            token, project, "condition.read", (ResourceRef("condition_scope", component_id),)
        ) as (connection, _):
            if kind == "condition":
                item = data.condition(self, connection, project, identity, version)
                return {
                    "project_id": str(project),
                    "condition_id": str(identity),
                    "code": item["code"],
                    "version": str(item["version"]),
                    "component_id": str(item["asset_id"]),
                    "component_version": str(item["asset_version"]),
                    "title": item["title"],
                    "tracking_state": item["tracking_state"],
                    "professional_state": None,
                    "event_id": str(item["event_id"]),
                    "created_at": item["created_at"],
                }
            if kind == "link":
                item = repository.get_revision(
                    connection,
                    schema=self.schema,
                    project_id=project,
                    entity="association",
                    identity=identity,
                    version=version,
                )
                if not item:
                    raise AuthError("RESOURCE_UNAVAILABLE", 404)
                candidate = row(
                    connection,
                    f"SELECT candidate_id FROM {self.ns}.candidate_condition_links WHERE project_id=:p AND id=:id",
                    {"p": project, "id": identity},
                )
                return data.public(
                    {
                        k: item[k]
                        for k in (
                            "project_id",
                            "link_id",
                            "version",
                            "condition_id",
                            "condition_version",
                            "relation_state",
                            "scope_basis",
                            "event_id",
                            "created_at",
                        )
                    }
                    | {"candidate_id": candidate["candidate_id"]}
                )
            value = repository.read_event(
                connection, schema=self.schema, project_id=project, event_id=identity
            )
            if not value:
                raise AuthError("RESOURCE_UNAVAILABLE", 404)
            for part in [*value["condition_changes"], *value["association_changes"]]:
                if (
                    data.condition(self, connection, project, part["condition_id"])["asset_id"]
                    != component_id
                ):
                    raise AuthError("RESOURCE_UNAVAILABLE", 404)
            receipt = row(
                connection,
                f"SELECT r.id,r.decision_id,r.decision_version,r.expert_account_id,r.expert_actor_id,r.review_assignment_id,r.professional_scope,r.source_reference,r.authority_reason,r.proposal_fingerprint,r.consumed_at FROM {self.ns}.condition_authority_receipts r JOIN {self.ns}.condition_operations o ON (o.project_id,o.id)=(r.project_id,r.operation_id) WHERE o.project_id=:p AND o.result->'result'->>'event_id'=:id",
                {"p": project, "id": str(identity)},
            )
            return {
                "project_id": str(project),
                "component_id": str(component_id),
                "event": data.public(value["event"]),
                "condition_changes": data.public(value["condition_changes"]),
                "association_changes": data.public(value["association_changes"]),
                "participants": data.public(value["participants"]),
                "authority": data.public(dict(receipt)) if receipt else None,
            }

    def listing(self, token, project, component_id, *, limit=50, cursor=None):
        if not 1 <= limit <= 100:
            raise AuthError("REQUEST_VALIDATION_FAILED", 422)
        with self.authorization.resources(
            token, project, "condition.read", (ResourceRef("condition_scope", component_id),)
        ) as (connection, decisions):
            account = decisions[0].principal.account_id
            cursor_account = UUID(
                bytes=hashlib.sha256(account.bytes + project.bytes + component_id.bytes).digest()[
                    :16
                ]
            )
            after = (
                self.authorization._decode_cursor(cursor, cursor_account) if cursor else UUID(int=0)
            )
            values = data.all_rows(
                connection,
                f"SELECT c.id,c.code,v.version,v.title,v.tracking_state FROM {self.ns}.conditions c JOIN {self.ns}.condition_versions v ON (v.project_id,v.condition_id,v.version)=(c.project_id,c.id,c.current_version) WHERE c.project_id=:p AND c.asset_id=:a AND c.id>:after ORDER BY c.id LIMIT :limit",
                {"p": project, "a": component_id, "after": after, "limit": limit + 1},
            )
            return {
                "items": data.public(values[:limit]),
                "component_id": str(component_id),
                "next_cursor": self.authorization._encode_cursor(
                    values[limit - 1]["id"], cursor_account
                )
                if len(values) > limit
                else None,
                "evaluated_at": decisions[0].evaluated_at,
            }

    def active_links(self, token, project, identity):
        component_id = self.locate(project, "condition", identity)
        with self.authorization.resources(
            token, project, "condition.read", (ResourceRef("condition_scope", component_id),)
        ) as (connection, decisions):
            item = data.condition(self, connection, project, identity, lock=True)
            values = data.links(self, connection, project, [identity])
            if len(values) > MAX_READABLE_ACTIVE_LINKS:
                raise AuthError("CONDITION_SCOPE_LIMIT", 422)
            return {
                "condition_id": str(identity),
                "condition_version": str(item["version"]),
                "items": data.public(values),
                "evaluated_at": decisions[0].evaluated_at,
            }

    def candidate_source(self, token, project, identity):
        with self.auth.transaction() as connection:
            candidate = row(
                connection,
                f"SELECT c.*,o.asset_id,o.asset_version,b.execution_id FROM {self.ns}.observation_candidates c JOIN {self.ns}.observation_versions o ON (o.project_id,o.observation_id,o.version)=(c.project_id,c.observation_id,c.observation_version) LEFT JOIN {self.ns}.observation_execution_bindings b ON (b.project_id,b.observation_id)=(c.project_id,c.observation_id) WHERE c.project_id=:p AND c.id=:id",
                {"p": project, "id": identity},
            )
            if candidate is None:
                raise AuthError("RESOURCE_UNAVAILABLE", 404)
            chain = data.chain(
                self, connection, project, candidate["asset_id"], candidate["asset_version"]
            )
            components = [a for a in chain if a.kind == "component"]
            if len(components) != 1:
                raise AuthError("RESOURCE_UNAVAILABLE", 404)
            component_id = components[0].asset_id
        with self.authorization.resources(
            token, project, "condition.read", (ResourceRef("condition_scope", component_id),)
        ):
            return data.public(
                {
                    "project_id": project,
                    "component_id": component_id,
                    "candidate_id": identity,
                    "observation_id": candidate["observation_id"],
                    "observation_version": candidate["observation_version"],
                    "execution_id": candidate["execution_id"],
                    "point_id": candidate["asset_id"],
                    "point_version": candidate["asset_version"],
                    "origin_kind": candidate["origin_kind"],
                    "created_at": candidate["created_at"],
                }
            )

    def history(self, token, project, identity, *, limit=50, cursor=None):
        if not 1 <= limit <= 100:
            raise AuthError("REQUEST_VALIDATION_FAILED", 422)
        component_id = self.locate(project, "condition", identity)
        with self.authorization.resources(
            token, project, "condition.read", (ResourceRef("condition_scope", component_id),)
        ) as (connection, decisions):
            account = decisions[0].principal.account_id
            cursor_account = UUID(
                bytes=hashlib.sha256(
                    account.bytes + project.bytes + identity.bytes + b"condition-events-time-v2"
                ).digest()[:16]
            )
            after = self.authorization._decode_cursor(cursor, cursor_account) if cursor else None
            boundary = (
                f"""AND (e.created_at, e.id) < (
                    SELECT created_at, id FROM {self.ns}.condition_change_events
                    WHERE project_id=:p AND id=:after
                )"""
                if after is not None
                else ""
            )
            values = data.all_rows(
                connection,
                f"""WITH related AS (
                    SELECT event_id FROM {self.ns}.condition_versions
                    WHERE project_id=:p AND condition_id=:id
                    UNION
                    SELECT event_id FROM {self.ns}.candidate_condition_link_versions
                    WHERE project_id=:p AND condition_id=:id
                    UNION
                    SELECT event_id FROM {self.ns}.condition_lineage_participants
                    WHERE project_id=:p AND condition_id=:id
                )
                SELECT e.* FROM {self.ns}.condition_change_events e
                JOIN related ON related.event_id=e.id
                WHERE e.project_id=:p {boundary}
                ORDER BY e.created_at DESC, e.id DESC LIMIT :limit""",
                {"p": project, "id": identity, "after": after, "limit": limit + 1},
            )
            return {
                "condition_id": str(identity),
                "items": data.public(values[:limit]),
                "next_cursor": self.authorization._encode_cursor(
                    values[limit - 1]["id"], cursor_account
                )
                if len(values) > limit
                else None,
                "evaluated_at": decisions[0].evaluated_at,
            }
