"""Caller-owned transactions for T036-authorized internal callers.

These helpers do not upload bytes, grant a purpose, validate field facts or run
models. The only local verifier reads actual bytes and keeps uploaded_at NULL.
"""

import hashlib
import json
from pathlib import Path
from uuid import uuid4

from sqlalchemy import text

from citong.infrastructure.database import TEST_SCHEMA
from citong.modules.observations.models import VersionConflict


def _ns(schema):
    if schema != "citong" and not TEST_SCHEMA.fullmatch(schema):
        raise ValueError("evidence_schema_not_allowed")
    return '"' + schema + '"'


def _author(author):
    return {
        "account": author.account_id,
        "membership": author.membership_id,
        "authorization": author.authorization_version,
    }


def _json(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, sort_keys=True)


def verify_local_bytes(path):
    """Byte integrity only. Full decoder, object existence and upload are T040."""
    data = Path(path).read_bytes()
    if not data:
        raise ValueError("empty_evidence_file")
    return {"sha256": hashlib.sha256(data).hexdigest(), "byte_length": len(data)}


def register_file(connection, *, schema, project_id, author, metadata, inputs=()):
    ns = _ns(schema)
    identity = uuid4()
    values = dict(metadata)
    values.update(
        id=identity, project=project_id, expected_input_count=len(inputs), **_author(author)
    )
    defaults = {
        "width": None,
        "height": None,
        "exif_orientation": None,
        "verification_reference": None,
        "storage_reference": None,
        "uploaded_at": None,
        "uploaded_time_source": "unknown",
        "transform_version": None,
        "transform_parameters": {},
        "model_run": None,
    }
    for key, default in defaults.items():
        values.setdefault(key, default)
    values["transform_parameters"] = _json(values["transform_parameters"])
    values["model_run"] = _json(values["model_run"]) if values["model_run"] is not None else None
    connection.execute(
        text(
            f"INSERT INTO {ns}.evidence_files (id,project_id,file_kind,sha256,byte_length,media_type,width,height,exif_orientation,source_kind,source_reference,byte_state,verification_reference,storage_reference,uploaded_at,uploaded_time_source,transform_kind,transform_version,transform_parameters,model_run,expected_input_count,author_account_id,author_membership_id,author_authorization_version) VALUES (:id,:project,:file_kind,:sha256,:byte_length,:media_type,:width,:height,:exif_orientation,:source_kind,:source_reference,:byte_state,:verification_reference,:storage_reference,:uploaded_at,:uploaded_time_source,:transform_kind,:transform_version,CAST(:transform_parameters AS jsonb),CAST(:model_run AS jsonb),:expected_input_count,:account,:membership,:authorization)"
        ),
        values,
    )
    for index, (source_id, role) in enumerate(inputs):
        connection.execute(
            text(
                f"INSERT INTO {ns}.evidence_file_inputs(project_id,output_file_id,input_file_id,input_role,ordinal) VALUES (:project,:output,:input,:role,:ordinal)"
            ),
            {
                "project": project_id,
                "output": identity,
                "input": source_id,
                "role": role,
                "ordinal": index,
            },
        )
    return identity


def record_capture(
    connection,
    *,
    schema,
    project_id,
    author,
    original_file_id,
    asset,
    context_reference,
    privacy_state,
    privacy_reference,
    allowed_uses,
    authorization_reference,
    retention_basis,
    limitations,
    captured_at=None,
    capture_time_source="unknown",
    time_certainty="unknown",
    retain_until=None,
):
    ns, identity = _ns(schema), uuid4()
    connection.execute(
        text(
            f"INSERT INTO {ns}.evidence_captures(id,project_id,original_file_id,asset_id,asset_version,asset_kind,context_reference,captured_at,capture_time_source,time_certainty,privacy_state,privacy_reference,allowed_uses,authorization_reference,retention_basis,retain_until,limitations,author_account_id,author_membership_id,author_authorization_version) VALUES (:id,:project,:original,:asset,:asset_version,:asset_kind,:context,:captured,:time_source,:certainty,:privacy,:privacy_ref,:uses,:permission,:retention,:until,:limitations,:account,:membership,:authorization)"
        ),
        {
            "id": identity,
            "project": project_id,
            "original": original_file_id,
            "asset": asset.asset_id,
            "asset_version": asset.version,
            "asset_kind": asset.kind,
            "context": context_reference,
            "captured": captured_at,
            "time_source": capture_time_source,
            "certainty": time_certainty,
            "privacy": privacy_state,
            "privacy_ref": privacy_reference,
            "uses": list(allowed_uses),
            "permission": authorization_reference,
            "retention": retention_basis,
            "until": retain_until,
            "limitations": limitations,
            **_author(author),
        },
    )
    return identity


def create_coordinate_space(connection, *, schema, project_id, working_image_id, original_file_id):
    ns, identity = _ns(schema), uuid4()
    connection.execute(
        text(
            f"INSERT INTO {ns}.evidence_coordinate_spaces(id,project_id,working_image_id,original_file_id,transform_spec) SELECT :id,:project,w.id,o.id,jsonb_build_object('algorithm','exif-boundary-v1','orientation',o.exif_orientation,'raw_width',o.width,'raw_height',o.height,'working_width',w.width,'working_height',w.height) FROM {ns}.evidence_files w JOIN {ns}.evidence_files o ON o.project_id=w.project_id WHERE w.project_id=:project AND w.id=:work AND o.id=:original"
        ),
        {
            "id": identity,
            "project": project_id,
            "work": working_image_id,
            "original": original_file_id,
        },
    )
    if (
        connection.execute(
            text(f"SELECT id FROM {ns}.evidence_coordinate_spaces WHERE project_id=:p AND id=:id"),
            {"p": project_id, "id": identity},
        ).scalar_one_or_none()
        is None
    ):
        raise ValueError("coordinate_input_unavailable")
    return identity


def append_annotation(
    connection,
    *,
    schema,
    project_id,
    author,
    working_image_id,
    coordinate_space_id,
    geometry,
    label,
    reason,
    annotation_id=None,
    expected_version=None,
    model_output_file_id=None,
):
    ns, identity = _ns(schema), uuid4()
    if annotation_id is None:
        if expected_version is not None:
            raise ValueError("new_annotation_has_no_previous_version")
        annotation_id, version = uuid4(), 1
        connection.execute(
            text(f"INSERT INTO {ns}.evidence_annotations(id,project_id) VALUES (:id,:p)"),
            {"id": annotation_id, "p": project_id},
        )
    else:
        if (
            isinstance(expected_version, bool)
            or not isinstance(expected_version, int)
            or expected_version < 1
        ):
            raise ValueError("positive_expected_version_required")
        version = connection.execute(
            text(
                f"UPDATE {ns}.evidence_annotations SET current_version=current_version+1 WHERE project_id=:p AND id=:id AND current_version=:expected RETURNING current_version"
            ),
            {"p": project_id, "id": annotation_id, "expected": expected_version},
        ).scalar_one_or_none()
        if version is None:
            raise VersionConflict("annotation_version_conflict_or_unavailable")
    connection.execute(
        text(
            f"INSERT INTO {ns}.evidence_annotation_versions(id,project_id,annotation_id,version,working_image_id,coordinate_space_id,geometry,label,origin_kind,model_output_file_id,reason,author_account_id,author_membership_id,author_authorization_version) VALUES (:id,:p,:annotation,:version,:work,:space,CAST(:geometry AS jsonb),:label,:origin,:model,:reason,:account,:membership,:authorization)"
        ),
        {
            "id": identity,
            "p": project_id,
            "annotation": annotation_id,
            "version": version,
            "work": working_image_id,
            "space": coordinate_space_id,
            "geometry": _json(geometry),
            "label": label,
            "origin": "model" if model_output_file_id else "human",
            "model": model_output_file_id,
            "reason": reason,
            **_author(author),
        },
    )
    return {"annotation_id": annotation_id, "version": version, "id": identity}


def create_snapshot(
    connection, *, schema, project_id, author, files, annotation_version_ids=(), reason
):
    ns, identity = _ns(schema), uuid4()
    members = [
        {"file_id": str(file_id), "capture_id": str(capture_id), "role": role}
        for file_id, capture_id, role in files
    ]
    manifest = {
        "files": sorted(members, key=lambda row: row["file_id"]),
        "annotations": sorted(str(v) for v in annotation_version_ids),
    }
    connection.execute(
        text(
            f"INSERT INTO {ns}.evidence_snapshots(id,project_id,manifest,reason,author_account_id,author_membership_id,author_authorization_version) VALUES (:id,:p,CAST(:manifest AS jsonb),:reason,:account,:membership,:authorization)"
        ),
        {
            "id": identity,
            "p": project_id,
            "manifest": _json(manifest),
            "reason": reason,
            **_author(author),
        },
    )
    for member in members:
        connection.execute(
            text(
                f"INSERT INTO {ns}.evidence_snapshot_files(project_id,snapshot_id,file_id,capture_id,role) VALUES (:p,:id,:file_id,:capture_id,:role)"
            ),
            dict(member, p=project_id, id=identity),
        )
    for annotation in annotation_version_ids:
        connection.execute(
            text(
                f"INSERT INTO {ns}.evidence_snapshot_annotations(project_id,snapshot_id,annotation_version_id) VALUES (:p,:id,:annotation)"
            ),
            {"p": project_id, "id": identity, "annotation": annotation},
        )
    return identity


def read_snapshot(connection, *, schema, project_id, snapshot_id):
    """Exact immutable snapshot only, never current annotation heads."""
    ns = _ns(schema)
    snapshot = (
        connection.execute(
            text(
                f"SELECT id,manifest,manifest::text AS manifest_text,manifest_sha256,created_at FROM {ns}.evidence_snapshots WHERE project_id=:p AND id=:id"
            ),
            {"p": project_id, "id": snapshot_id},
        )
        .mappings()
        .one_or_none()
    )
    if snapshot is None:
        return None
    files = (
        connection.execute(
            text(
                f"SELECT sf.role,sf.capture_id,to_jsonb(f) AS file,to_jsonb(c) AS capture FROM {ns}.evidence_snapshot_files sf JOIN {ns}.evidence_files f ON f.project_id=sf.project_id AND f.id=sf.file_id JOIN {ns}.evidence_captures c ON c.project_id=sf.project_id AND c.id=sf.capture_id WHERE sf.project_id=:p AND sf.snapshot_id=:id ORDER BY sf.file_id::text"
            ),
            {"p": project_id, "id": snapshot_id},
        )
        .mappings()
        .all()
    )
    annotations = (
        connection.execute(
            text(
                f"SELECT to_jsonb(av) AS annotation,to_jsonb(cs) AS coordinate_space FROM {ns}.evidence_snapshot_annotations sa JOIN {ns}.evidence_annotation_versions av ON av.project_id=sa.project_id AND av.id=sa.annotation_version_id JOIN {ns}.evidence_coordinate_spaces cs ON cs.project_id=av.project_id AND cs.id=av.coordinate_space_id WHERE sa.project_id=:p AND sa.snapshot_id=:id ORDER BY av.id::text"
            ),
            {"p": project_id, "id": snapshot_id},
        )
        .mappings()
        .all()
    )
    inputs = (
        connection.execute(
            text(
                f"SELECT i.output_file_id,i.input_file_id,i.input_role,i.ordinal FROM {ns}.evidence_file_inputs i JOIN {ns}.evidence_snapshot_files sf ON sf.project_id=i.project_id AND sf.file_id=i.output_file_id WHERE sf.project_id=:p AND sf.snapshot_id=:id ORDER BY i.output_file_id::text,i.ordinal"
            ),
            {"p": project_id, "id": snapshot_id},
        )
        .mappings()
        .all()
    )
    return dict(
        snapshot,
        files=[dict(v) for v in files],
        annotations=[dict(v) for v in annotations],
        inputs=[dict(v) for v in inputs],
    )


def bind_observation_snapshot(
    connection, *, schema, project_id, observation_id, expected_version, snapshot_id, author, reason
):
    """Append a version; never patch the immutable pending T032 version."""
    ns = _ns(schema)
    if (
        isinstance(expected_version, bool)
        or not isinstance(expected_version, int)
        or expected_version < 1
    ):
        raise ValueError("positive_expected_version_required")
    version = connection.execute(
        text(
            f"UPDATE {ns}.observations SET current_version=current_version+1 WHERE project_id=:p AND id=:id AND current_version=:expected RETURNING current_version"
        ),
        {"p": project_id, "id": observation_id, "expected": expected_version},
    ).scalar_one_or_none()
    if version is None:
        raise VersionConflict("observation_version_conflict_or_unavailable")
    connection.execute(
        text(
            f"INSERT INTO {ns}.observation_versions(project_id,observation_id,version,asset_id,asset_version,asset_kind,observed_at,time_certainty,visible_description,limitations,source_kind,source_reference,evidence_snapshot_id,evidence_state,reason,author_account_id,author_membership_id,author_authorization_version) SELECT project_id,observation_id,:version,asset_id,asset_version,asset_kind,observed_at,time_certainty,visible_description,limitations,source_kind,source_reference,:snapshot,'bound',:reason,:account,:membership,:authorization FROM {ns}.observation_versions WHERE project_id=:p AND observation_id=:id AND version=:expected"
        ),
        {
            "p": project_id,
            "id": observation_id,
            "expected": expected_version,
            "version": version,
            "snapshot": snapshot_id,
            "reason": reason,
            **_author(author),
        },
    )
    return version


def add_evidence_candidate(
    connection,
    *,
    schema,
    project_id,
    observation_id,
    observation_version,
    snapshot_id,
    working_image_id,
    coordinate_space_id,
    box,
    author,
    reason,
    key,
    label_hint=None,
):
    ns, identity = _ns(schema), uuid4()
    if len(box) != 4 or any(isinstance(v, bool) or not isinstance(v, (int, float)) for v in box):
        raise ValueError("numeric_four_coordinate_box_required")
    _json(box)  # Reject NaN/Infinity before DB binding; SQL independently checks bounds.
    connection.execute(
        text(
            f"INSERT INTO {ns}.observation_candidates(id,project_id,observation_id,observation_version,candidate_key,origin_kind,label_hint,x1,y1,x2,y2,evidence_snapshot_id,working_image_id,coordinate_space_id,reason,author_account_id,author_membership_id,author_authorization_version) VALUES (:id,:p,:observation,:version,:key,'human',:label,:x1,:y1,:x2,:y2,:snapshot,:work,:space,:reason,:account,:membership,:authorization)"
        ),
        {
            "id": identity,
            "p": project_id,
            "observation": observation_id,
            "version": observation_version,
            "key": key,
            "label": label_hint,
            "x1": box[0],
            "y1": box[1],
            "x2": box[2],
            "y2": box[3],
            "snapshot": snapshot_id,
            "work": working_image_id,
            "space": coordinate_space_id,
            "reason": reason,
            **_author(author),
        },
    )
    return identity
