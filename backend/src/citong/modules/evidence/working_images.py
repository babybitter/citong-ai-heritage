from uuid import UUID

from sqlalchemy import text

from citong.modules.identity.authentication import AuthError


def snapshot_preview(connection, ns, project, member):
    file, capture = member["file"], member["capture"]
    stored = (
        connection.execute(
            text(
                f"SELECT w.*, s.id AS coordinate_space_id, s.transform_spec FROM {ns}.storage_objects w "
                f"JOIN {ns}.evidence_coordinate_spaces s ON (s.project_id,s.working_image_id)=(w.project_id,w.file_id) "
                f"JOIN {ns}.storage_objects o ON (o.project_id,o.file_id,o.upload_id)=(w.project_id,s.original_file_id,w.upload_id) "
                f"JOIN {ns}.evidence_captures c ON (c.project_id,c.original_file_id)=(o.project_id,o.file_id) "
                f"JOIN {ns}.upload_intents u ON (u.project_id,u.id)=(w.project_id,w.upload_id) "
                "WHERE w.project_id=:p AND w.file_id=:f AND c.id=:c AND w.representation='normalized' "
                "AND o.representation='original' AND w.state='registered' AND o.state='registered' "
                "AND w.integrity_fault_code IS NULL AND o.integrity_fault_code IS NULL AND u.state='confirmed' "
                "AND c.retain_until>clock_timestamp() AND c.privacy_state IN ('reviewed_clear','redacted') "
                "AND c.allowed_uses @> ARRAY['store','review'] FOR SHARE OF w,o,u,c,s"
            ),
            {"p": project, "f": UUID(file["id"]), "c": UUID(capture["id"])},
        )
        .mappings()
        .one_or_none()
    )
    if (
        not stored
        or file["file_kind"] != "derived"
        or file["byte_state"] != "storage_confirmed"
        or file["transform_kind"] != "normalize_orientation"
        or stored["sha256"] != file["sha256"]
    ):
        raise AuthError("OBSERVATION_EVIDENCE_UNAVAILABLE", 409)
    return stored


def storage_reference(stored):
    return {
        key: stored[key]
        for key in (
            "project_id",
            "id",
            "generation",
            "sha256",
            "byte_length",
            "media_type",
            "object_version_id",
        )
    }
