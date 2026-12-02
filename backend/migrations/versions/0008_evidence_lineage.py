"""T033 immutable evidence lineage. Storage confirmation remains T040's boundary."""

from pathlib import Path

from alembic import op
from sqlalchemy import text

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None


def upgrade():
    connection = op.get_bind()
    schema = op.get_context().config.attributes["schema"]
    quoted = connection.dialect.identifier_preparer.quote_schema(schema)
    source = Path(__file__).with_suffix(".sql").read_text(encoding="utf-8")
    source = source.replace(
        "SET search_path FROM CURRENT", f"SET search_path = pg_catalog, {quoted}, pg_temp"
    )
    connection.execute(text(source))


def downgrade():
    # Never erase evidence bindings to force a downgrade. A populated binding
    # deliberately fails this guard; forward repair or T029 restore is required.
    connection = op.get_bind()
    connection.execute(
        text(
            "ALTER TABLE observation_versions ADD CONSTRAINT ck_evidence_downgrade_empty CHECK(evidence_snapshot_id IS NULL)"
        )
    )
    connection.execute(
        text(
            "ALTER TABLE observation_candidates ADD CONSTRAINT ck_candidate_geometry_pending_t033 CHECK(x1 IS NULL AND y1 IS NULL AND x2 IS NULL AND y2 IS NULL)"
        )
    )
    connection.execute(text("DROP TRIGGER bound_candidate_evidence ON observation_candidates"))
    connection.execute(text("DROP TRIGGER bound_observation_evidence ON observation_versions"))
    for name in (
        "fk_candidate_evidence_space",
        "fk_candidate_observation_snapshot",
        "ck_candidate_evidence_geometry",
    ):
        op.drop_constraint(name, "observation_candidates")
    for name in ("evidence_snapshot_id", "working_image_id", "coordinate_space_id"):
        op.drop_column("observation_candidates", name)
    for name in (
        "fk_observation_evidence_snapshot",
        "uq_observation_evidence_snapshot",
        "ck_observation_evidence_binding",
        "ck_evidence_downgrade_empty",
    ):
        op.drop_constraint(name, "observation_versions")
    connection.execute(
        text(
            "ALTER TABLE observation_versions ADD CHECK(evidence_state='pending_t033'), ADD CHECK(evidence_snapshot_id IS NULL)"
        )
    )
    connection.execute(
        text("ALTER TABLE evidence_annotations DROP CONSTRAINT fk_annotation_current")
    )
    for table in (
        "evidence_snapshot_annotations",
        "evidence_snapshot_files",
        "evidence_snapshots",
        "evidence_annotation_versions",
        "evidence_annotations",
        "evidence_coordinate_spaces",
        "evidence_captures",
        "evidence_file_inputs",
        "evidence_files",
    ):
        op.drop_table(table)
    for signature in (
        "ct_evidence_observation_binding()",
        "ct_evidence_snapshot_complete()",
        "ct_evidence_snapshot_hash()",
        "ct_evidence_child_transaction()",
        "ct_evidence_annotation_published()",
        "ct_evidence_space_valid()",
        "ct_evidence_file_complete()",
        "ct_evidence_input_guard()",
        "ct_evidence_geometry_valid(jsonb)",
    ):
        connection.execute(text(f"DROP FUNCTION {signature}"))
