"""Privileged OPS mapping verification, not an HTTP export or a backup/restore tool.

The caller must already possess the configured backend database/object credentials
and an approved OPS execution scope. No user-selected bucket/key is accepted.
"""

from sqlalchemy import text

from citong.modules.evidence.repository import _ns
from citong.modules.storage.core import ContentExpectation, ObjectLocator, StorageFault

INTEGRITY_CODES = frozenset(
    {
        "STORAGE_OBJECT_MISSING",
        "STORAGE_OBJECT_BINDING_MISMATCH",
        "UPLOAD_HASH_MISMATCH",
        "UPLOAD_SIZE_MISMATCH",
    }
)


def record_integrity_fault(engine, *, schema, object_id, project_id, code):
    if code not in INTEGRITY_CODES:
        return
    ns = _ns(schema)
    with engine.begin() as connection:
        connection.execute(
            text(
                f"UPDATE {ns}.storage_objects SET integrity_fault_code=:code,integrity_fault_at=clock_timestamp() "
                "WHERE id=:id AND project_id=:p AND state IN ('verified','registered') AND integrity_fault_code IS NULL"
            ),
            {"code": code, "id": object_id, "p": project_id},
        )


def verify_backup_mapping(engine, *, schema, project_id, store):
    """Exact file→object map + actual GET; no deletion, copy, restore or HTTP route.

    Caller receives sensitive internal locators. The result is not a consistent
    DB/object snapshot: T109/T116 still must freeze and actually restore one.
    """
    ns = _ns(schema)
    with engine.connect() as connection:
        rows = (
            connection.execute(
                text(
                    f"SELECT o.*,f.file_kind,f.source_kind,f.verification_reference,f.created_at AS file_created_at,"
                    f"coalesce((SELECT array_agg(i.input_file_id ORDER BY i.ordinal) FROM {ns}.evidence_file_inputs i "
                    "WHERE i.project_id=f.project_id AND i.output_file_id=f.id),ARRAY[]::uuid[]) AS input_ids,"
                    f"u.hold AS upload_hold FROM {ns}.storage_objects o JOIN {ns}.evidence_files f "
                    "ON (f.project_id,f.id)=(o.project_id,o.file_id) "
                    f"JOIN {ns}.upload_intents u ON (u.project_id,u.id)=(o.project_id,o.upload_id) "
                    "WHERE o.project_id=:p AND o.state='registered' ORDER BY f.creation_order"
                ),
                {"p": project_id},
            )
            .mappings()
            .all()
        )
    result = []
    for row in rows:
        if row["integrity_fault_code"]:
            raise StorageFault("STORAGE_INTEGRITY_FAILURE")
        locator = ObjectLocator(project_id, row["id"], row["generation"])
        expectation = ContentExpectation(row["sha256"], row["byte_length"], row["media_type"])
        try:
            with store.read_verified(locator, expectation, version_id=row["object_version_id"]):
                pass
        except StorageFault as error:
            record_integrity_fault(
                engine, schema=schema, object_id=row["id"], project_id=project_id, code=error.code
            )
            raise
        result.append(
            {
                "project_id": str(project_id),
                "file_id": str(row["file_id"]),
                "file_kind": row["file_kind"],
                "source_kind": row["source_kind"],
                "object_id": str(row["id"]),
                "generation": str(row["generation"]),
                "bucket_alias": "configured-evidence-bucket",
                "object_key": locator.key,
                "version_id": row["object_version_id"],
                "sha256": row["sha256"],
                "byte_length": row["byte_length"],
                "input_file_ids": [str(v) for v in row["input_ids"]],
                "verification_reference": row["verification_reference"],
                "hold": row["hold"] or row["upload_hold"],
                "created_at": row["file_created_at"].isoformat(),
                "actual_bytes_verified": True,
            }
        )
    return {
        "scope": "internal OPS mapping verification; not snapshot/backup/restore",
        "project_id": str(project_id),
        "files": result,
    }
