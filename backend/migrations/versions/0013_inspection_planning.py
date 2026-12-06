from pathlib import Path

from alembic import op
from sqlalchemy import text

__doc__ = "Synchronous inspection plans and narrow audit vocabulary."
revision = "0013"
down_revision = "0012"
branch_labels = None
depends_on = None


def execute(source):
    connection = op.get_bind()
    schema = op.get_context().config.attributes["schema"]
    quoted = connection.dialect.identifier_preparer.quote_schema(schema)
    connection.execute(
        text(
            source.replace(
                "SET search_path FROM CURRENT", f"SET search_path = pg_catalog, {quoted}, pg_temp"
            )
        )
    )


def upgrade():
    execute(Path(__file__).with_suffix(".sql").read_text(encoding="utf-8"))


def downgrade():
    execute("""
    DO $$ BEGIN
    IF EXISTS(SELECT 1 FROM inspection_plans) OR EXISTS(SELECT 1 FROM inspection_executions)
     OR EXISTS(SELECT 1 FROM inspection_operations) OR EXISTS(SELECT 1 FROM inspection_command_key_identity)
     OR EXISTS(SELECT 1 FROM business_audit_events WHERE payload->>'fingerprint_version'='T047-v1')
    THEN RAISE EXCEPTION 'inspection_planning_downgrade_requires_empty_history' USING ERRCODE='23514'; END IF;
    END $$;
    ALTER TABLE inspection_executions DROP CONSTRAINT fk_inspection_execution_head;
    ALTER TABLE inspection_plans DROP CONSTRAINT fk_inspection_plan_head;
    DROP TABLE inspection_authority_receipts;
    DROP TABLE inspection_submission_items;
    DROP TABLE inspection_execution_versions;
    DROP TABLE inspection_executions;
    DROP TABLE inspection_plan_points;
    DROP TABLE inspection_plan_versions;
    DROP TABLE inspection_plans;
    DROP TABLE inspection_operations;
    DROP TABLE inspection_command_key_identity;
    DROP FUNCTION ct_inspection_revision_guard();
    DROP FUNCTION ct_inspection_operation_guard();
    DROP FUNCTION ct_inspection_submission_guard();
    DROP FUNCTION ct_inspection_append_scope();
    DROP FUNCTION ct_inspection_final_snapshot_guard();
    DROP FUNCTION ct_inspection_receipt_guard();
    DROP FUNCTION ct_inspection_snapshot_matches(jsonb,uuid,boolean);
    """)
    original = Path(__file__).with_name("0012_asset_commands.sql").read_text(encoding="utf-8")
    execute(original[original.index("DO $$ DECLARE old_name text; BEGIN") :])
