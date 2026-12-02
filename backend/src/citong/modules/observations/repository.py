"""Transactional persistence for callers already authorized by T036.

Caller owns one transaction and must roll back on any exception. These functions
do not establish real identity, field truth, permissions or professional signoff.
"""

from uuid import UUID, uuid4

from sqlalchemy import text

from citong.infrastructure.database import TEST_SCHEMA
from citong.modules.observations.models import (
    AssetReference,
    Author,
    ObservationInput,
    TargetCondition,
    VersionConflict,
)


def _ns(schema):
    if schema != "citong" and not TEST_SCHEMA.fullmatch(schema):
        raise ValueError("observation_schema_not_allowed")
    return '"' + schema + '"'


def _execute(connection, sql, values):
    return connection.execute(text(sql), values)


def _author(author):
    return {
        "account": author.account_id,
        "member": author.membership_id,
        "authorization": author.authorization_version,
    }


def _asset(asset):
    return {"asset": asset.asset_id, "asset_version": asset.version, "asset_kind": asset.kind}


def _event(connection, ns, project_id, author, kind, reason):
    if not reason.strip():
        raise ValueError("change_reason_required")
    event = uuid4()
    _execute(
        connection,
        f"INSERT INTO {ns}.condition_change_events "
        "(id,project_id,event_kind,reason,author_account_id,author_membership_id,author_authorization_version) "
        "VALUES (:id,:project,:kind,:reason,:account,:member,:authorization)",
        dict(id=event, project=project_id, kind=kind, reason=reason, **_author(author)),
    )
    return event


def _advance(connection, ns, table, project_id, identity, expected_version):
    if (
        isinstance(expected_version, bool)
        or not isinstance(expected_version, int)
        or expected_version < 1
    ):
        raise ValueError("positive_expected_version_required")
    # table is selected exclusively by module constants, never a caller value.
    version = _execute(
        connection,
        f"UPDATE {ns}.{table} SET current_version=current_version+1 "
        "WHERE project_id=:project AND id=:id AND current_version=:expected RETURNING current_version",
        {"project": project_id, "id": identity, "expected": expected_version},
    ).scalar_one_or_none()
    if version is None:
        raise VersionConflict("version_conflict_or_unavailable")
    return version


def _lock_conditions(connection, ns, project_id, expected_versions):
    """All existing condition rows are locked in UUID order before any link row.

    Read versions again after locks: a joined pre-wait statement snapshot is not
    a reliable view of a concurrently committed revision under READ COMMITTED.
    """
    heads = (
        _execute(
            connection,
            f"SELECT id,current_version FROM {ns}.conditions "
            "WHERE project_id=:project AND id=ANY(:ids) ORDER BY id FOR UPDATE",
            {"project": project_id, "ids": list(expected_versions)},
        )
        .mappings()
        .all()
    )
    if len(heads) != len(expected_versions):
        raise VersionConflict("condition_unavailable")
    states = {}
    for head in heads:
        expected = expected_versions[head["id"]]
        if expected is not None:
            if isinstance(expected, bool) or not isinstance(expected, int) or expected < 1:
                raise ValueError("positive_expected_condition_version_required")
            if expected != head["current_version"]:
                raise VersionConflict("condition_version_changed")
        states[head["id"]] = _execute(
            connection,
            f"SELECT tracking_state FROM {ns}.condition_versions "
            "WHERE project_id=:project AND condition_id=:id AND version=:version",
            {"project": project_id, "id": head["id"], "version": head["current_version"]},
        ).scalar_one()
    return states


def _link_condition(connection, ns, project_id, link_id):
    identity = _execute(
        connection,
        f"SELECT condition_id FROM {ns}.candidate_condition_links "
        "WHERE project_id=:project AND id=:id",
        {"project": project_id, "id": link_id},
    ).scalar_one_or_none()
    if identity is None:
        raise VersionConflict("association_unavailable")
    return identity


def _observation_version(connection, ns, project_id, observation_id, version, data, author, reason):
    _execute(
        connection,
        f"INSERT INTO {ns}.observation_versions "
        "(project_id,observation_id,version,asset_id,asset_version,asset_kind,observed_at,time_certainty,"
        "visible_description,limitations,source_kind,source_reference,reason,author_account_id,author_membership_id,author_authorization_version) "
        "VALUES (:project,:id,:version,:asset,:asset_version,:asset_kind,:observed,:certainty,"
        ":description,:limitations,:source_kind,:source_reference,:reason,:account,:member,:authorization)",
        dict(
            project=project_id,
            id=observation_id,
            version=version,
            observed=data.observed_at,
            certainty=data.time_certainty,
            description=data.description,
            limitations=data.limitations,
            source_kind=data.source_kind,
            source_reference=data.source_reference,
            reason=reason,
            **_asset(data.asset),
            **_author(author),
        ),
    )


def create_observation(
    connection,
    *,
    schema,
    project_id: UUID,
    code: str,
    data: ObservationInput,
    author: Author,
    reason: str,
) -> UUID:
    ns = _ns(schema)
    identity = uuid4()
    _execute(
        connection,
        f"INSERT INTO {ns}.observations(id,project_id,code) VALUES (:id,:project,:code)",
        {"id": identity, "project": project_id, "code": code},
    )
    _observation_version(connection, ns, project_id, identity, 1, data, author, reason)
    return identity


def revise_observation(
    connection,
    *,
    schema,
    project_id,
    observation_id,
    expected_version,
    data: ObservationInput,
    author: Author,
    reason,
):
    ns = _ns(schema)
    version = _advance(connection, ns, "observations", project_id, observation_id, expected_version)
    _observation_version(connection, ns, project_id, observation_id, version, data, author, reason)
    return version


def add_candidate(
    connection,
    *,
    schema,
    project_id,
    observation_id,
    observation_version,
    key,
    author: Author,
    reason,
    label_hint=None,
    origin_kind="human",
    model_reference=None,
    confidence=None,
    box=None,
):
    ns = _ns(schema)
    identity = uuid4()
    if box is not None:
        raise ValueError("candidate_geometry_requires_T033_image_and_coordinate_space")
    coords = (None, None, None, None)
    _execute(
        connection,
        f"INSERT INTO {ns}.observation_candidates "
        "(id,project_id,observation_id,observation_version,candidate_key,origin_kind,model_reference,label_hint,confidence,"
        "x1,y1,x2,y2,reason,author_account_id,author_membership_id,author_authorization_version) "
        "VALUES (:id,:project,:observation,:version,:key,:origin,:model,:label,:confidence,:x1,:y1,:x2,:y2,:reason,:account,:member,:authorization)",
        dict(
            id=identity,
            project=project_id,
            observation=observation_id,
            version=observation_version,
            key=key,
            origin=origin_kind,
            model=model_reference,
            label=label_hint,
            confidence=confidence,
            x1=coords[0],
            y1=coords[1],
            x2=coords[2],
            y2=coords[3],
            reason=reason,
            **_author(author),
        ),
    )
    return identity


def _new_condition(connection, ns, project_id, event, code, title, asset):
    identity = uuid4()
    _execute(
        connection,
        f"INSERT INTO {ns}.conditions(id,project_id,code,asset_id,asset_version,asset_kind,created_event_id) "
        "VALUES (:id,:project,:code,:asset,:asset_version,:asset_kind,:event)",
        dict(id=identity, project=project_id, code=code, event=event, **_asset(asset)),
    )
    _execute(
        connection,
        f"INSERT INTO {ns}.condition_versions(project_id,condition_id,version,title,tracking_state,event_id) "
        "VALUES (:project,:id,1,:title,'tracking',:event)",
        {"project": project_id, "id": identity, "title": title, "event": event},
    )
    return identity


def create_condition(
    connection, *, schema, project_id, code, title, asset: AssetReference, author: Author, reason
):
    ns = _ns(schema)
    event = _event(connection, ns, project_id, author, "create_condition", reason)
    return _new_condition(connection, ns, project_id, event, code, title, asset)


def revise_condition(
    connection,
    *,
    schema,
    project_id,
    condition_id,
    expected_version,
    title,
    tracking_state,
    author: Author,
    reason,
):
    ns = _ns(schema)
    event = _event(connection, ns, project_id, author, "revise_condition", reason)
    _lock_conditions(connection, ns, project_id, {condition_id: expected_version})
    version = _advance(connection, ns, "conditions", project_id, condition_id, expected_version)
    _execute(
        connection,
        f"INSERT INTO {ns}.condition_versions(project_id,condition_id,version,title,tracking_state,event_id) "
        "VALUES (:project,:id,:version,:title,:state,:event)",
        {
            "project": project_id,
            "id": condition_id,
            "version": version,
            "title": title,
            "state": tracking_state,
            "event": event,
        },
    )
    return version


def _write_link_version(
    connection,
    ns,
    project_id,
    identity,
    version,
    condition,
    condition_version,
    state,
    scope_basis,
    event,
):
    _execute(
        connection,
        f"INSERT INTO {ns}.candidate_condition_link_versions "
        "(project_id,link_id,version,condition_id,condition_version,relation_state,scope_basis,event_id) "
        "VALUES (:project,:id,:version,:condition,:condition_version,:state,:basis,:event)",
        {
            "project": project_id,
            "id": identity,
            "version": version,
            "condition": condition,
            "condition_version": condition_version,
            "state": state,
            "basis": scope_basis,
            "event": event,
        },
    )


def _activate(
    connection, ns, project_id, candidate, condition, condition_version, scope_basis, event
):
    states = _lock_conditions(connection, ns, project_id, {condition: condition_version})
    if states[condition] not in {"draft", "tracking"}:
        raise VersionConflict("condition_not_trackable")
    existing = (
        _execute(
            connection,
            f"SELECT l.id,l.current_version,v.relation_state FROM {ns}.candidate_condition_links l "
            f"JOIN {ns}.candidate_condition_link_versions v ON v.project_id=l.project_id AND v.link_id=l.id AND v.version=l.current_version "
            "WHERE l.project_id=:project AND l.candidate_id=:candidate AND l.condition_id=:condition FOR UPDATE OF l",
            {"project": project_id, "candidate": candidate, "condition": condition},
        )
        .mappings()
        .one_or_none()
    )
    if existing:
        if existing["relation_state"] != "unlinked":
            raise VersionConflict("association_already_active")
        identity = existing["id"]
        version = _advance(
            connection,
            ns,
            "candidate_condition_links",
            project_id,
            identity,
            existing["current_version"],
        )
    else:
        identity, version = uuid4(), 1
        _execute(
            connection,
            f"INSERT INTO {ns}.candidate_condition_links(id,project_id,candidate_id,condition_id) "
            "VALUES (:id,:project,:candidate,:condition)",
            {"id": identity, "project": project_id, "candidate": candidate, "condition": condition},
        )
    _write_link_version(
        connection,
        ns,
        project_id,
        identity,
        version,
        condition,
        condition_version,
        "active",
        scope_basis,
        event,
    )
    return identity


def associate(
    connection,
    *,
    schema,
    project_id,
    candidate_id,
    condition_id,
    condition_version,
    scope_basis,
    author: Author,
    reason,
):
    ns = _ns(schema)
    event = _event(connection, ns, project_id, author, "link", reason)
    return _activate(
        connection,
        ns,
        project_id,
        candidate_id,
        condition_id,
        condition_version,
        scope_basis,
        event,
    )


def _retire(connection, ns, project_id, link_id, expected_version, scope_basis, event):
    version = _advance(
        connection, ns, "candidate_condition_links", project_id, link_id, expected_version
    )
    old = (
        _execute(
            connection,
            f"SELECT l.candidate_id,v.condition_id,v.condition_version,v.relation_state "
            f"FROM {ns}.candidate_condition_links l JOIN {ns}.candidate_condition_link_versions v "
            "ON v.project_id=l.project_id AND v.link_id=l.id WHERE l.project_id=:project AND l.id=:id AND v.version=:version",
            {"project": project_id, "id": link_id, "version": expected_version},
        )
        .mappings()
        .one()
    )
    if old["relation_state"] != "active":
        raise VersionConflict("association_not_active")
    _write_link_version(
        connection,
        ns,
        project_id,
        link_id,
        version,
        old["condition_id"],
        old["condition_version"],
        "unlinked",
        scope_basis,
        event,
    )
    return old


def unlink(
    connection,
    *,
    schema,
    project_id,
    link_id,
    expected_version,
    scope_basis,
    author: Author,
    reason,
):
    ns = _ns(schema)
    event = _event(connection, ns, project_id, author, "unlink", reason)
    condition = _link_condition(connection, ns, project_id, link_id)
    _lock_conditions(connection, ns, project_id, {condition: None})
    _retire(connection, ns, project_id, link_id, expected_version, scope_basis, event)
    return event


def correct_association(
    connection,
    *,
    schema,
    project_id,
    link_id,
    expected_version,
    target_condition_id,
    target_condition_version,
    scope_basis,
    author: Author,
    reason,
):
    ns = _ns(schema)
    event = _event(connection, ns, project_id, author, "correct", reason)
    source_condition = _link_condition(connection, ns, project_id, link_id)
    _lock_conditions(
        connection,
        ns,
        project_id,
        {source_condition: None, target_condition_id: target_condition_version},
    )
    old = _retire(connection, ns, project_id, link_id, expected_version, scope_basis, event)
    new_link = _activate(
        connection,
        ns,
        project_id,
        old["candidate_id"],
        target_condition_id,
        target_condition_version,
        scope_basis,
        event,
    )
    return event, new_link


def restructure(
    connection,
    *,
    schema,
    project_id,
    kind,
    source_versions: dict[UUID, int],
    targets: tuple[TargetCondition, ...],
    author: Author,
    reason,
):
    """Apply explicit candidate destinations, never infer them from similarity."""
    if kind not in {"merge", "split"}:
        raise ValueError("merge_or_split_required")
    ns = _ns(schema)
    event = _event(connection, ns, project_id, author, kind, reason)
    states = _lock_conditions(connection, ns, project_id, source_versions)
    if any(state not in {"draft", "tracking"} for state in states.values()):
        raise VersionConflict("source_condition_not_trackable")
    for source, expected in sorted(source_versions.items(), key=lambda pair: str(pair[0])):
        version = _advance(connection, ns, "conditions", project_id, source, expected)
        _execute(
            connection,
            f"INSERT INTO {ns}.condition_versions(project_id,condition_id,version,title,tracking_state,event_id) "
            f"SELECT project_id,condition_id,:new,title,'superseded',:event FROM {ns}.condition_versions "
            "WHERE project_id=:project AND condition_id=:id AND version=:old",
            {"project": project_id, "id": source, "old": expected, "new": version, "event": event},
        )
        _execute(
            connection,
            f"INSERT INTO {ns}.condition_lineage_participants VALUES (:project,:event,:condition,'source',:old,:new)",
            {
                "project": project_id,
                "event": event,
                "condition": source,
                "old": expected,
                "new": version,
            },
        )
    old_links = (
        _execute(
            connection,
            f"SELECT l.id,l.current_version FROM {ns}.candidate_condition_links l "
            f"JOIN {ns}.candidate_condition_link_versions v ON v.project_id=l.project_id AND v.link_id=l.id AND v.version=l.current_version "
            "WHERE l.project_id=:project AND l.condition_id=ANY(:sources) AND v.relation_state='active' ORDER BY l.id FOR UPDATE OF l",
            {"project": project_id, "sources": list(source_versions)},
        )
        .mappings()
        .all()
    )
    for link in old_links:
        _retire(connection, ns, project_id, link["id"], link["current_version"], reason, event)
    created = []
    for target in targets:
        condition = _new_condition(
            connection, ns, project_id, event, target.code, target.title, target.asset
        )
        created.append(condition)
        _execute(
            connection,
            f"INSERT INTO {ns}.condition_lineage_participants VALUES (:project,:event,:condition,'target',NULL,1)",
            {"project": project_id, "event": event, "condition": condition},
        )
        for candidate in target.candidate_ids:
            _activate(
                connection, ns, project_id, candidate, condition, 1, target.scope_basis, event
            )
    return event, tuple(created)


def get_revision(connection, *, schema, project_id, entity, identity, version):
    tables = {
        "observation": ("observation_versions", "observation_id"),
        "condition": ("condition_versions", "condition_id"),
        "association": ("candidate_condition_link_versions", "link_id"),
    }
    if (
        entity not in tables
        or isinstance(version, bool)
        or not isinstance(version, int)
        or version < 1
    ):
        raise ValueError("known_entity_and_positive_exact_version_required")
    table, key = tables[entity]
    row = (
        _execute(
            connection,
            f"SELECT * FROM {_ns(schema)}.{table} WHERE project_id=:project AND {key}=:id AND version=:version",
            {"project": project_id, "id": identity, "version": version},
        )
        .mappings()
        .one_or_none()
    )
    return dict(row) if row else None


def read_event(connection, *, schema, project_id, event_id):
    ns = _ns(schema)
    event = (
        _execute(
            connection,
            f"SELECT * FROM {ns}.condition_change_events WHERE project_id=:project AND id=:id",
            {"project": project_id, "id": event_id},
        )
        .mappings()
        .one_or_none()
    )
    if event is None:
        return None
    result = {"event": dict(event)}
    for key, table in (
        ("participants", "condition_lineage_participants"),
        ("condition_changes", "condition_versions"),
        ("association_changes", "candidate_condition_link_versions"),
    ):
        result[key] = [
            dict(row)
            for row in _execute(
                connection,
                f"SELECT * FROM {ns}.{table} WHERE project_id=:project AND event_id=:id",
                {"project": project_id, "id": event_id},
            ).mappings()
        ]
    return result
