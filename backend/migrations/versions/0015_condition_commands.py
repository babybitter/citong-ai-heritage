from pathlib import Path

from alembic import op
from sqlalchemy import text

__doc__ = "Durable condition commands and server authority consumption receipts."
revision = "0015"
down_revision = "0014"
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
    IF EXISTS(SELECT 1 FROM condition_command_key_identity)
     OR EXISTS(SELECT 1 FROM condition_operations)
     OR EXISTS(SELECT 1 FROM condition_command_events)
     OR EXISTS(SELECT 1 FROM condition_authority_receipts)
     OR EXISTS(SELECT 1 FROM resource_authorizations WHERE allowed_actions && ARRAY['condition.read','condition.create','condition.change.apply'])
    THEN RAISE EXCEPTION 'condition_commands_downgrade_requires_empty_history' USING ERRCODE='23514'; END IF;
    END $$;
    ALTER TABLE condition_operations DROP CONSTRAINT fk_condition_operation_event;
    DROP TABLE condition_authority_receipts;
    DROP TABLE condition_command_events;
    DROP FUNCTION ct_condition_operation_guard() CASCADE;
    DROP FUNCTION ct_condition_final_command_guard() CASCADE;
    DROP FUNCTION ct_condition_command_result_matches(jsonb,condition_operations);
    DROP TABLE condition_operations;
    DROP TABLE condition_command_key_identity;
    DROP FUNCTION ct_condition_command_event_guard();
    DROP FUNCTION ct_condition_authority_receipt_guard();
    DROP FUNCTION ct_condition_component_at(uuid,uuid,bigint);
    """)
    prior = Path(__file__).with_name("0010_business_audit.sql").read_text(encoding="utf-8")
    execute(
        prior[
            prior.index("DO $$ DECLARE old_name text; BEGIN") : prior.index(
                "CREATE TABLE business_audit_events"
            )
        ]
    )
