import json
from uuid import uuid4

from sqlalchemy import text

from citong.modules.assets.commands import CreateAsset
from citong.modules.assets.contexts import check_confirmation, proposal_for
from citong.modules.assets.repository import get_current_asset
from citong.modules.identity.authentication import AuthError

PARENTS = {
    "site": set(),
    "building": {"site"},
    "component": {"site", "building"},
    "point": {"site", "building", "component"},
}


def current(connection, service, project, asset, *, lock=False):
    if lock:
        connection.execute(
            text(
                f"SELECT id FROM {service.ns}.heritage_assets WHERE project_id=:project AND id=:id FOR UPDATE"
            ),
            {"project": project, "id": asset},
        )
    result = get_current_asset(
        connection, schema=service.schema, project_id=project, asset_id=asset
    )
    if result is None:
        raise AuthError("RESOURCE_UNAVAILABLE", 404)
    return result


def ancestors(connection, service, project, kind, command):
    if kind == "site":
        if command.parent_id is not None:
            raise AuthError("ASSET_PARENT_INVALID", 422)
        return []
    if command.parent_id is None:
        raise AuthError("ASSET_PARENT_INVALID", 422)
    parent = current(connection, service, project, command.parent_id, lock=True)
    if parent.kind not in PARENTS[kind]:
        raise AuthError("ASSET_PARENT_INVALID", 422)
    if parent.version != int(command.parent_version):
        raise AuthError("RESOURCE_VERSION_CONFLICT", 409)
    chain = [parent]
    while chain[-1].parent_id is not None:
        item = current(connection, service, project, chain[-1].parent_id, lock=True)
        if (
            item.asset_id in {a.asset_id for a in chain}
            or len(chain) >= 3
            or item.kind not in PARENTS[chain[-1].kind]
        ):
            raise AuthError("ASSET_PARENT_INVALID", 422)
        chain.append(item)
    if command.status not in {"inactive", "archived"} and any(
        a.status in {"inactive", "archived"} for a in chain
    ):
        raise AuthError("ASSET_ANCESTOR_INACTIVE", 409)
    if command.status == "active" and any(a.status != "active" for a in chain):
        raise AuthError("ASSET_ANCESTOR_INACTIVE", 409)
    return chain


def apply_revision(connection, service, decision, command, asset_id=None):
    project = decision.project.id
    old = (
        None
        if isinstance(command, CreateAsset)
        else current(connection, service, project, asset_id, lock=True)
    )
    if old and old.version != int(command.expected_version):
        raise AuthError("RESOURCE_VERSION_CONFLICT", 409)
    if old and old.version >= 9223372036854775807:
        raise AuthError("RESOURCE_VERSION_CONFLICT", 409)
    kind = old.kind if old else command.kind
    chain = ancestors(connection, service, project, kind, command)
    asset_id = asset_id or uuid4()
    version = old.version + 1 if old else 1
    source = (
        "design_fixture"
        if (old and old.source_kind == "design_fixture")
        else service.new_source_kind
    )
    verification = "draft" if command.location_description else "unknown"
    source_reference = command.source_reference
    proposal = None
    confirmation = None
    if command.status == "active":
        if kind == "point" and (
            not command.location_description or not command.recapture_requirements
        ):
            raise AuthError("REQUEST_VALIDATION_FAILED", 422)
        fields = command.model_dump(mode="json")
        fields.update(kind=str(kind), code=old.code if old else command.code)
        proposal = proposal_for(project, asset_id, version, fields, chain)
        confirmation = check_confirmation(
            service.activation_reader, connection, proposal, decision.evaluated_at
        )
        verification = "confirmed"
        source = "design_fixture" if source == "design_fixture" else "field_verified"
        source_reference = confirmation.source_reference
    if old is None:
        exists = connection.execute(
            text(
                f"SELECT 1 FROM {service.ns}.heritage_assets WHERE project_id=:project AND code=:code"
            ),
            {"project": project, "code": command.code},
        ).first()
        if exists:
            raise AuthError("ASSET_CODE_CONFLICT", 409)
        place = None
        if kind == "site":
            place = command.place_id
            if place:
                if (
                    connection.execute(
                        text(
                            f"SELECT 1 FROM {service.ns}.heritage_assets WHERE project_id=:project AND place_id=:place"
                        ),
                        {"project": project, "place": place},
                    ).first()
                    is None
                ):
                    raise AuthError("RESOURCE_UNAVAILABLE", 404)
            else:
                place = uuid4()
                connection.execute(
                    text(f"INSERT INTO {service.ns}.heritage_places(id) VALUES(:id)"), {"id": place}
                )
        elif command.place_id is not None:
            raise AuthError("ASSET_PARENT_INVALID", 422)
        connection.execute(
            text(
                f"INSERT INTO {service.ns}.heritage_assets(id,project_id,code,kind,place_id) VALUES(:id,:project,:code,:kind,:place)"
            ),
            {
                "id": asset_id,
                "project": project,
                "code": command.code,
                "kind": kind,
                "place": place,
            },
        )
    else:
        row = connection.execute(
            text(
                f"UPDATE {service.ns}.heritage_assets SET current_version=:version WHERE project_id=:project AND id=:id AND current_version=:expected RETURNING id"
            ),
            {"project": project, "id": asset_id, "version": version, "expected": old.version},
        ).first()
        if row is None:
            raise AuthError("RESOURCE_VERSION_CONFLICT", 409)
    parent = chain[0] if chain else None
    connection.execute(
        text(
            f"INSERT INTO {service.ns}.heritage_asset_versions(project_id,asset_id,version,kind,name,status,parent_id,parent_version,parent_kind,location_description,location_verification,recapture_requirements,source_kind,source_reference,changed_by_account_id,changed_by_membership_id,changed_by_authorization_version,reason) VALUES(:project,:id,:version,:kind,:name,:status,:parent,:pv,:pk,:location,:verification,:recapture,:source,:reference,:account,:member,:authorization,:reason)"
        ),
        {
            "project": project,
            "id": asset_id,
            "version": version,
            "kind": kind,
            "name": command.name,
            "status": command.status,
            "parent": parent.asset_id if parent else None,
            "pv": parent.version if parent else None,
            "pk": parent.kind if parent else None,
            "location": command.location_description,
            "verification": verification,
            "recapture": command.recapture_requirements,
            "source": source,
            "reference": source_reference,
            "account": decision.principal.account_id,
            "member": decision.project.membership_id,
            "authorization": decision.project.authorization_version,
            "reason": command.reason,
        },
    )
    if confirmation:
        connection.execute(
            text(
                f"INSERT INTO {service.ns}.asset_activation_records(project_id,asset_id,asset_version,confirmation_id,expert_subject_id,manager_subject_id,proposal_sha256,ancestor_versions,source_reference,valid_from,valid_until) VALUES(:project,:asset,:version,:confirmation,:expert,:manager,:sha,CAST(:ancestors AS jsonb),:reference,:start,:end)"
            ),
            {
                "project": project,
                "asset": asset_id,
                "version": version,
                "confirmation": confirmation.confirmation_id,
                "expert": confirmation.expert_subject_id,
                "manager": confirmation.manager_subject_id,
                "sha": proposal.payload_sha256,
                "ancestors": json.dumps(
                    [{"asset_id": str(a), "version": str(v)} for a, v in proposal.ancestors]
                ),
                "reference": confirmation.source_reference,
                "start": confirmation.valid_from,
                "end": confirmation.valid_until,
            },
        )
    return (
        old,
        current(connection, service, project, asset_id),
        (proposal, confirmation) if proposal else None,
    )
