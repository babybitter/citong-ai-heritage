from pathlib import Path

from alembic import op
from sqlalchemy import text

__doc__ = "Observation bindings, durable commands and trusted supplement receipts."
revision = "0014"
down_revision = "0013"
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
    IF EXISTS(SELECT 1 FROM observation_execution_bindings)
     OR EXISTS(SELECT 1 FROM observation_command_key_identity)
     OR EXISTS(SELECT 1 FROM observation_operations)
     OR EXISTS(SELECT 1 FROM observation_command_events)
     OR EXISTS(SELECT 1 FROM inspection_supplement_receipts)
     OR EXISTS(SELECT 1 FROM inspection_execution_versions WHERE state IN ('awaiting_review','needs_supplement'))
    THEN RAISE EXCEPTION 'observation_commands_downgrade_requires_empty_history' USING ERRCODE='23514'; END IF;
    END $$;
    DROP TRIGGER validate_bound_observation_revision ON observation_versions;
    ALTER TABLE observation_operations DROP CONSTRAINT fk_observation_operation_event;
    DROP TABLE inspection_supplement_receipts;
    DROP TABLE observation_command_events;
    DROP TABLE observation_operations;
    DROP TABLE observation_command_key_identity;
    DROP TABLE observation_execution_bindings;
    DROP FUNCTION ct_observation_execution_binding_guard();
    DROP FUNCTION ct_observation_command_snapshot_matches(jsonb,uuid,uuid,text);
    DROP FUNCTION ct_observation_command_event_guard();
    DROP FUNCTION ct_observation_operation_guard();
    DROP FUNCTION ct_observation_final_operation_guard();
    DROP FUNCTION ct_inspection_supplement_receipt_guard();
    ALTER TABLE inspection_execution_versions DROP CONSTRAINT ck_inspection_state_v14;
    ALTER TABLE inspection_execution_versions ADD CONSTRAINT ck_inspection_state_v13
     CHECK(state IN ('draft','submitted','cancelled'));
    """)
    original = Path(__file__).with_name("0013_inspection_planning.sql").read_text(encoding="utf-8")
    for name in (
        "ct_inspection_revision_guard",
        "ct_inspection_receipt_guard",
        "ct_inspection_submission_guard",
        "ct_validate_business_audit",
    ):
        function_start = original.index("FUNCTION " + name + "(")
        start = original.rfind("CREATE", 0, function_start)
        end = original.index("END $$;", start) + len("END $$;")
        execute(original[start:end].replace("CREATE FUNCTION", "CREATE OR REPLACE FUNCTION", 1))
