import hashlib
from uuid import UUID

from sqlalchemy import text

from citong.modules.assets.commands import canonical
from citong.modules.assets.repository import get_asset_revision, get_current_asset
from citong.modules.authorization.models import ResourceFacts, ResourceRef
from citong.modules.conditions.commands import MAX_ACTIVE_LINKS, MAX_READABLE_ACTIVE_LINKS
from citong.modules.evidence.repository import read_snapshot
from citong.modules.evidence.working_images import snapshot_preview, storage_reference
from citong.modules.identity.authentication import AuthError
from citong.modules.inspections.repository import get_execution, lock_domain, row


def public(value):
    if isinstance(value, UUID):
        return str(value)
    if isinstance(value, (tuple, list)):
        return [public(v) for v in value]
    if isinstance(value, dict):
        return {
            k: str(v) if v is not None and (k.endswith("version") or k == "version") else public(v)
            for k, v in value.items()
            if k != "creating_transaction"
        }
    if hasattr(value, "isoformat"):
        return value.isoformat()
    return value


def all_rows(connection, sql, values):
    return [dict(r) for r in connection.execute(text(sql), values).mappings().all()]


def chain(service, connection, project, identity, version=None, *, available=False):
    result = []
    while identity is not None:
        if len(result) >= 4 or identity in {r.asset_id for r in result}:
            raise AuthError("CONDITION_SCOPE_CONFLICT", 409)
        if version is None:
            connection.execute(
                text(
                    f"SELECT id FROM {service.ns}.heritage_assets WHERE project_id=:p AND id=:id FOR UPDATE"
                ),
                {"p": project, "id": identity},
            )
            item = get_current_asset(
                connection, schema=service.schema, project_id=project, asset_id=identity
            )
        else:
            item = get_asset_revision(
                connection,
                schema=service.schema,
                project_id=project,
                asset_id=identity,
                version=version,
            )
        if item is None or (
            available
            and (
                item.status != "active"
                or (item.kind == "point" and item.location_verification != "confirmed")
            )
        ):
            raise AuthError("CONDITION_SCOPE_CONFLICT", 409)
        result.append(item)
        identity, version = item.parent_id, item.parent_version if version is not None else None
    return result


def component(service, connection, project, identity, expected=None, *, available=True):
    values = chain(service, connection, project, identity, available=available)
    if values[0].kind != "component" or (
        expected is not None and values[0].version != int(expected)
    ):
        raise AuthError("CONDITION_SCOPE_CONFLICT", 409)
    return values[0]


def point_scope(service, connection, project, point, version, component_id):
    historical = chain(service, connection, project, point, version)
    current = chain(service, connection, project, point, available=True)
    if historical[0].kind != "point" or any(
        len([a for a in values if a.kind == "component" and a.asset_id == component_id]) != 1
        for values in (historical, current)
    ):
        raise AuthError("CONDITION_SCOPE_CONFLICT", 409)
    return {
        name: [
            {"asset_id": str(a.asset_id), "version": str(a.version), "kind": str(a.kind)}
            for a in values
        ]
        for name, values in (("historical_chain", historical), ("current_chain", current))
    }


class ScopeAdapter:
    def __init__(self, service):
        self.service = service

    def resolve(self, connection, resource_id, *, lock):
        s = self.service
        asset = row(
            connection,
            f"SELECT project_id,kind,current_version FROM {s.ns}.heritage_assets WHERE id=:id",
            {"id": resource_id},
        )
        if not asset or asset["kind"] != "component":
            return None
        if lock:
            lock_domain(connection, asset["project_id"])
            component(s, connection, asset["project_id"], resource_id, available=False)
        return ResourceFacts(
            ResourceRef("condition_scope", resource_id),
            asset["project_id"],
            asset["current_version"],
            frozenset({"condition.read", "condition.create", "condition.change.apply"}),
            "metadata",
            professional_required=False,
        )

    def list_ids(self, connection, project_id):
        return []


def condition(service, connection, project, identity, version=None, *, lock=False):
    head = row(
        connection,
        f"SELECT * FROM {service.ns}.conditions WHERE project_id=:p AND id=:id"
        + (" FOR UPDATE" if lock else ""),
        {"p": project, "id": identity},
    )
    if not head:
        raise AuthError("RESOURCE_UNAVAILABLE", 404)
    rev = row(
        connection,
        f"SELECT * FROM {service.ns}.condition_versions WHERE project_id=:p AND condition_id=:id AND version=:v",
        {"p": project, "id": identity, "v": version or head["current_version"]},
    )
    if not rev:
        raise AuthError("RESOURCE_UNAVAILABLE", 404)
    return {**head, **rev}


def links(service, connection, project, conditions, *, active=True):
    return all_rows(
        connection,
        f"SELECT l.id AS link_id,l.candidate_id,l.condition_id,v.* FROM {service.ns}.candidate_condition_links l JOIN {service.ns}.candidate_condition_link_versions v ON (v.project_id,v.link_id,v.version)=(l.project_id,l.id,l.current_version) WHERE l.project_id=:p AND l.condition_id=ANY(:ids)"
        + (" AND v.relation_state='active'" if active else "")
        + " ORDER BY l.id FOR UPDATE OF l",
        {"p": project, "ids": conditions},
    )


def evidence(service, connection, project, candidate):
    head = service.observations.observation(
        connection, project, candidate["observation_id"], lock=True
    )
    obs = service.observations.observation(
        connection, project, candidate["observation_id"], version=candidate["observation_version"]
    )
    if not obs["evidence_snapshot_id"]:
        raise AuthError("CONDITION_EVIDENCE_UNAVAILABLE", 409)
    execution = get_execution(connection, service.ns, project, obs["execution_id"], lock=True)
    submitted = row(
        connection,
        f"SELECT * FROM {service.ns}.inspection_submission_items WHERE project_id=:p AND execution_id=:e AND observation_id=:o AND observation_version=:ov ORDER BY execution_version DESC LIMIT 1",
        {"p": project, "e": execution["id"], "o": obs["id"], "ov": obs["version"]},
    )
    snapshot = read_snapshot(
        connection,
        schema=service.schema,
        project_id=project,
        snapshot_id=obs["evidence_snapshot_id"],
    )
    if (
        not submitted
        or not snapshot
        or not snapshot["files"]
        or submitted["snapshot_id"] != snapshot["id"]
        or submitted["manifest_sha256"] != snapshot["manifest_sha256"]
        or hashlib.sha256(snapshot["manifest_text"].encode()).hexdigest()
        != snapshot["manifest_sha256"]
    ):
        raise AuthError("CONDITION_EVIDENCE_UNAVAILABLE", 409)
    objects = []
    for file in snapshot["files"]:
        if file["role"] == "preview":
            stored = snapshot_preview(connection, service.ns, project, file)
            objects.append(storage_reference(stored))
            continue
        stored = row(
            connection,
            f"SELECT o.*,f.byte_state,c.privacy_state,c.allowed_uses,c.retain_until,u.state AS upload_state FROM {service.ns}.storage_objects o JOIN {service.ns}.evidence_files f ON (f.project_id,f.id)=(o.project_id,o.file_id) JOIN {service.ns}.evidence_captures c ON c.project_id=f.project_id AND c.original_file_id=f.id AND c.id=:c JOIN {service.ns}.upload_intents u ON (u.project_id,u.id)=(o.project_id,o.upload_id) WHERE o.project_id=:p AND o.file_id=:f AND o.representation='original' FOR SHARE OF o,f,c,u",
            {"p": project, "f": UUID(file["file"]["id"]), "c": UUID(file["capture"]["id"])},
        )
        now = connection.execute(text("SELECT clock_timestamp()")).scalar_one()
        if (
            not stored
            or stored["state"] != "registered"
            or stored["upload_state"] != "confirmed"
            or stored["byte_state"] != "storage_confirmed"
            or stored["integrity_fault_code"]
            or stored["privacy_state"] not in {"reviewed_clear", "redacted"}
            or not {"store", "review"}.issubset(stored["allowed_uses"])
            or stored["retain_until"] is None
            or stored["retain_until"] <= now
            or stored["sha256"] != file["file"]["sha256"]
        ):
            raise AuthError("CONDITION_EVIDENCE_UNAVAILABLE", 409)
        objects.append(
            {
                k: stored[k]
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
    return {
        "observation_id": obs["id"],
        "version": obs["version"],
        "current_observation_version": head["version"],
        "execution_id": execution["id"],
        "execution_version": execution["version"],
        "execution_state": execution["state"],
        "submitted_execution_version": submitted["execution_version"],
        "snapshot_id": snapshot["id"],
        "manifest_sha256": snapshot["manifest_sha256"],
        "point_id": obs["point_id"],
        "point_version": obs["point_version"],
    }, objects


def proposal(service, connection, project, request):
    c = request.command
    scope = component(service, connection, project, c.component_id, c.component_version)
    ids = sorted([r.condition_id for r in c.conditions], key=str)
    states = [condition(service, connection, project, i, lock=True) for i in ids]
    if any(
        s["asset_id"] != scope.asset_id
        or s["asset_kind"] != "component"
        or s["tracking_state"] not in {"draft", "tracking"}
        or s["version"] != int(next(r.version for r in c.conditions if r.condition_id == s["id"]))
        for s in states
    ):
        raise AuthError("CONDITION_SCOPE_CONFLICT", 409)
    for s in states:
        chain(service, connection, project, s["asset_id"], s["asset_version"])
    active = links(service, connection, project, ids)
    expected = {(r.link_id, int(r.version)) for r in c.active_links}
    if len(active) == MAX_READABLE_ACTIVE_LINKS and request.kind == "unlink":
        expected.add((request.target_id, int(c.expected_link_version)))
    if {(r["link_id"], r["version"]) for r in active} != expected:
        raise AuthError("RESOURCE_VERSION_CONFLICT", 409)
    candidate_ids = {r["candidate_id"] for r in active}
    if request.kind == "link":
        if ids != [c.condition_id]:
            raise AuthError("REQUEST_VALIDATION_FAILED", 422)
        if len(active) >= MAX_ACTIVE_LINKS and c.candidate_id not in candidate_ids:
            raise AuthError("CONDITION_SCOPE_LIMIT", 422)
        candidate_ids.add(c.candidate_id)
    elif request.kind in {"unlink", "correct"}:
        found = [
            r
            for r in active
            if r["link_id"] == request.target_id and r["version"] == int(c.expected_link_version)
        ]
        if len(found) != 1 or set(ids) != (
            {found[0]["condition_id"], c.target_condition_id}
            if request.kind == "correct"
            else {found[0]["condition_id"]}
        ):
            raise AuthError("RESOURCE_VERSION_CONFLICT", 409)
        if request.kind == "correct" and c.target_condition_id == found[0]["condition_id"]:
            raise AuthError("REQUEST_VALIDATION_FAILED", 422)
    else:
        if (request.kind == "merge" and len(ids) < 2) or (
            request.kind == "split" and ids != [request.target_id]
        ):
            raise AuthError("REQUEST_VALIDATION_FAILED", 422)
        if (
            not candidate_ids
            or {i for t in c.targets for i in t.candidate_ids} != candidate_ids
            or len({t.code for t in c.targets}) != len(c.targets)
        ):
            raise AuthError("RESOURCE_VERSION_CONFLICT", 409)
    candidates = all_rows(
        connection,
        f"SELECT * FROM {service.ns}.observation_candidates WHERE project_id=:p AND id=ANY(:ids) ORDER BY id",
        {"p": project, "ids": sorted(candidate_ids, key=str)},
    )
    if len(candidates) != len(candidate_ids):
        raise AuthError("RESOURCE_UNAVAILABLE", 404)
    observations, objects = [], []
    for candidate in candidates:
        item, files = evidence(service, connection, project, candidate)
        item.update(
            point_scope(
                service,
                connection,
                project,
                item["point_id"],
                item["point_version"],
                scope.asset_id,
            )
        )
        observations.append(item)
        objects.extend(files)
    history = all_rows(
        connection,
        f"WITH RECURSIVE ancestors(id) AS (SELECT unnest(CAST(:ids AS uuid[])) UNION SELECT s.condition_id FROM ancestors a JOIN {service.ns}.condition_lineage_participants t ON t.project_id=:p AND t.condition_id=a.id AND t.participant_role='target' JOIN {service.ns}.condition_lineage_participants s ON s.project_id=t.project_id AND s.event_id=t.event_id AND s.participant_role='source') SELECT id FROM ancestors ORDER BY id",
        {"p": project, "ids": ids},
    )
    historical_ids = [r["id"] for r in history]
    historic_candidates = all_rows(
        connection,
        f"SELECT DISTINCT c.id,c.observation_id,c.author_account_id FROM {service.ns}.observation_candidates c LEFT JOIN {service.ns}.candidate_condition_links l ON (l.project_id,l.candidate_id)=(c.project_id,c.id) WHERE c.project_id=:p AND (l.condition_id=ANY(:conditions) OR c.id=ANY(:ids)) ORDER BY c.id",
        {"p": project, "conditions": historical_ids, "ids": sorted(candidate_ids, key=str)},
    )
    if len(historic_candidates) > 200:
        raise AuthError("CONDITION_SCOPE_LIMIT", 422)
    observation_ids = sorted({r["observation_id"] for r in historic_candidates}, key=str)
    accounts = {r["author_account_id"] for r in historic_candidates}
    source_rows = all_rows(
        connection,
        f"SELECT author_account_id FROM {service.ns}.observation_versions WHERE project_id=:p AND observation_id=ANY(:obs) UNION SELECT e.author_account_id FROM {service.ns}.condition_change_events e WHERE e.project_id=:p AND (EXISTS(SELECT 1 FROM {service.ns}.condition_versions v WHERE v.project_id=e.project_id AND v.event_id=e.id AND v.condition_id=ANY(:conditions)) OR EXISTS(SELECT 1 FROM {service.ns}.candidate_condition_link_versions v WHERE v.project_id=e.project_id AND v.event_id=e.id AND v.condition_id=ANY(:conditions))) UNION SELECT b.created_by_account_id FROM {service.ns}.observation_execution_bindings b WHERE b.project_id=:p AND b.observation_id=ANY(:obs) UNION SELECT v.changed_by_account_id FROM {service.ns}.inspection_execution_versions v JOIN {service.ns}.observation_execution_bindings b ON (b.project_id,b.execution_id)=(v.project_id,v.execution_id) WHERE b.project_id=:p AND b.observation_id=ANY(:obs)",
        {"p": project, "obs": observation_ids, "conditions": historical_ids},
    )
    accounts.update(r["author_account_id"] for r in source_rows)
    snapshots = all_rows(
        connection,
        f"SELECT DISTINCT evidence_snapshot_id AS id FROM {service.ns}.observation_versions WHERE project_id=:p AND observation_id=ANY(:ids) AND evidence_snapshot_id IS NOT NULL",
        {"p": project, "ids": observation_ids},
    )
    for snap in snapshots:
        snapshot = read_snapshot(
            connection, schema=service.schema, project_id=project, snapshot_id=snap["id"]
        )
        head = row(
            connection,
            f"SELECT author_account_id FROM {service.ns}.evidence_snapshots WHERE project_id=:p AND id=:id",
            {"p": project, "id": snap["id"]},
        )
        if not snapshot or not head:
            raise AuthError("CONDITION_EVIDENCE_UNAVAILABLE", 409)
        accounts.add(head["author_account_id"])
        for f in snapshot["files"]:
            accounts.update(UUID(f[key]["author_account_id"]) for key in ("capture", "file"))
        for a in snapshot["annotations"]:
            accounts.add(UUID(a["annotation"]["author_account_id"]))
    actors = all_rows(
        connection,
        f"SELECT id,actor_subject_id FROM {service.ns}.accounts WHERE id=ANY(:ids) ORDER BY id",
        {"ids": sorted(accounts, key=str)},
    )
    if len(actors) != len(accounts) or not actors:
        raise AuthError("CONDITION_AUTHORITY_INVALID", 409)
    value = public(
        {
            "project_id": project,
            "component_id": scope.asset_id,
            "component_version": scope.version,
            "command_kind": request.kind,
            "request_fingerprint": request.fingerprint,
            "conditions": states,
            "links": active,
            "candidates": candidates,
            "observations": observations,
            "objects": objects,
            "author_actor_ids": sorted({str(a["actor_subject_id"]) for a in actors}),
            "evidence_ready": bool(observations) and bool(objects),
        }
    )
    value["fingerprint"] = hashlib.sha256(canonical(value)).hexdigest()
    return value, objects
