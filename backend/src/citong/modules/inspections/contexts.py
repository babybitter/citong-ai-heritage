import hashlib
from dataclasses import asdict, dataclass
from datetime import datetime
from typing import Protocol
from uuid import UUID

from sqlalchemy import text

from citong.modules.assets.commands import canonical
from citong.modules.assets.writes import ancestors, current
from citong.modules.authorization.models import ResourceFacts, ResourceRef
from citong.modules.identity.authentication import AuthError
from citong.modules.inspections.repository import (
    get_execution,
    get_plan,
    identities,
    json_value,
    lock_domain,
    row,
)
from citong.modules.observations.models import AssetReference
from citong.modules.storage.contexts import CaptureContext


@dataclass(frozen=True)
class InspectionProposal:
    project_id: UUID
    plan_id: UUID
    plan_version: int
    execution_id: UUID
    execution_version: int
    assignee_account_id: UUID
    assignee_actor_id: UUID
    points: tuple[tuple[UUID, int], ...]

    def digest(self):
        return hashlib.sha256(canonical(json_value(asdict(self)))).hexdigest()


@dataclass(frozen=True)
class InspectionClearance:
    proposal: InspectionProposal
    record_id: UUID
    expert_actor_id: UUID
    manager_actor_id: UUID
    source_reference: str
    valid_from: datetime
    valid_until: datetime
    contexts: tuple[CaptureContext, ...]
    revoked: bool = False


class InspectionAuthorityReader(Protocol):
    def current(
        self, connection, proposal: InspectionProposal, now: datetime
    ) -> InspectionClearance | None: ...


def current_points(connection, service, project, points, *, active):
    for point in sorted(points, key=lambda p: str(p["asset_id"])):
        asset = current(connection, service, project, point["asset_id"], lock=True)
        if asset.kind != "point" or asset.version != int(point["asset_version"]):
            raise AuthError("RESOURCE_VERSION_CONFLICT", 409)
        chain = ancestors(connection, service, project, "point", asset)
        if active and (
            asset.status != "active"
            or asset.location_verification != "confirmed"
            or any(a.status != "active" for a in chain)
        ):
            raise AuthError("INSPECTION_POINT_UNAVAILABLE", 409)


def clearance(connection, service, proposal):
    if service.authority_reader is None:
        raise AuthError("INSPECTION_AUTHORITY_UNAVAILABLE", 503)
    now = connection.execute(text("SELECT clock_timestamp()")).scalar_one()
    result = service.authority_reader.current(connection, proposal, now)
    now = connection.execute(text("SELECT clock_timestamp()")).scalar_one()
    try:
        valid = (
            isinstance(result, InspectionClearance)
            and result.proposal == proposal
            and not result.revoked
            and all(
                isinstance(v, UUID)
                for v in (result.record_id, result.expert_actor_id, result.manager_actor_id)
            )
            and isinstance(result.source_reference, str)
            and 0 < len(result.source_reference.strip()) <= 256
            and result.valid_from.tzinfo is not None
            and result.valid_until.tzinfo is not None
            and result.valid_from <= now < result.valid_until
            and isinstance(result.contexts, tuple)
            and len(result.contexts) == len(proposal.points)
            and all(
                isinstance(c, CaptureContext)
                and c.asset.kind == "point"
                and c.source_kind in {"user_provided", "generated_fixture"}
                and c.privacy_state in {"reviewed_clear", "redacted"}
                and c.retain_until is not None
                and c.retain_until > now
                and {"capture", "store", "review"}.issubset(c.allowed_uses)
                for c in result.contexts
            )
            and {(c.asset.asset_id, c.asset.version) for c in result.contexts}
            == set(proposal.points)
        )
    except (AttributeError, TypeError):
        valid = False
    if not valid:
        raise AuthError("INSPECTION_AUTHORITY_INVALID", 409)
    return result


class InspectionAdapter:
    def __init__(self, service, kind):
        self.service = service
        self.ns = service.ns
        self.kind = kind

    def resolve(self, connection, resource_id, *, lock):
        if self.kind == "inspection_collection":
            found = row(
                connection, f"SELECT id FROM {self.ns}.projects WHERE id=:id", {"id": resource_id}
            )
            if not found:
                return None
            return ResourceFacts(
                ResourceRef(self.kind, resource_id),
                resource_id,
                1,
                frozenset({"inspection.plan.maintain", "task.read"}),
                "metadata",
                professional_required=False,
            )
        table = "inspection_plans" if self.kind == "inspection_plan" else "inspection_executions"
        project = connection.execute(
            text(f"SELECT project_id FROM {self.ns}.{table} WHERE id=:id"), {"id": resource_id}
        ).scalar_one_or_none()
        if project is None:
            return None
        item = (get_plan if self.kind == "inspection_plan" else get_execution)(
            connection, self.ns, project, resource_id, lock=lock
        )
        actions = (
            {"task.read", "inspection.plan.maintain", "inspection.start"}
            if self.kind == "inspection_plan"
            else {
                "task.read",
                "inspection.assign",
                "inspection.cancel",
                "observation.submit",
                "observation.supplement",
            }
        )
        if self.kind == "inspection" and item["state"] in {"draft", "needs_supplement"}:
            actions.add("capture.execute")
        return ResourceFacts(
            ResourceRef(self.kind, resource_id),
            project,
            item["version"],
            frozenset(actions),
            "metadata",
            professional_required=False,
        )

    def list_ids(self, connection, project_id):
        return [project_id] if self.kind == "inspection_collection" else []


class InspectionCaptureReader:
    def __init__(self, service):
        self.service = service
        self.ns = service.ns

    def _execution_id(self, connection, project, target, request, account):
        if target.kind == "upload_intent":
            item = row(
                connection,
                f"SELECT u.context_id FROM {self.ns}.upload_intents u JOIN {self.ns}.accounts a ON a.id=u.account_id AND a.actor_subject_id=u.actor_subject_id WHERE u.project_id=:p AND u.id=:id AND u.account_id=:a AND u.context_kind='inspection'",
                {"p": project, "id": target.id, "a": account},
            )
            return item["context_id"] if item else None
        payload = request.payload()
        ref = payload.get("context_ref", {})
        if (
            target.kind != "upload_collection"
            or ref.get("object_kind") != "inspection"
            or ref.get("object_id") != str(target.id)
            or ref.get("project_id") != str(project)
        ):
            return None
        return target.id

    def identity_accounts(self, connection, project, target, request, account):
        identity = self._execution_id(connection, project, target, request, account)
        return (
            identities(connection, self.ns, project, identity, execution=True) if identity else ()
        )

    def lock_authority_scope(self, connection, scope, request):
        lock_domain(connection, scope.project_id)

    def resolve(self, connection, decision, *, asset_ref, capture_claim, sha256):
        item = self.service.exact_assignee(connection, decision, decision.resource.ref.id)
        if item["state"] not in {"draft", "needs_supplement"}:
            raise AuthError("INSPECTION_STATE_CONFLICT", 409)
        if (
            asset_ref.project_id != decision.project.id
            or asset_ref.object_kind != "point"
            or (asset_ref.object_id, int(asset_ref.version))
            not in {(p["asset_id"], p["asset_version"]) for p in item["points"]}
        ):
            raise AuthError("RESOURCE_UNAVAILABLE", 404)
        current_points(connection, self.service, decision.project.id, item["points"], active=True)
        result = clearance(connection, self.service, self.service.proposal(item))
        self.service.valid_deadline(connection, item)
        return next(
            c
            for c in result.contexts
            if c.asset
            == AssetReference(asset_ref.object_id, int(asset_ref.version), asset_ref.object_kind)
        )

    def assert_result_visible(self, connection, decision, intent, result):
        item = self.service.exact_assignee(connection, decision, decision.resource.ref.id)
        if (
            item["state"] not in {"draft", "needs_supplement"}
            or intent["context_version"] != item["version"]
        ):
            raise AuthError("RESOURCE_VERSION_CONFLICT", 409)
        if intent["context_id"] != item["id"] or intent["context_kind"] != "inspection":
            raise AuthError("RESOURCE_UNAVAILABLE", 404)
        current_points(connection, self.service, decision.project.id, item["points"], active=True)
        clearance(connection, self.service, self.service.proposal(item))
        self.service.valid_deadline(connection, item)
