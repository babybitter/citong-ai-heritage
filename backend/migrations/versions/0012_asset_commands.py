from pathlib import Path

from alembic import op
from sqlalchemy import text

__doc__ = "Record asset commands and audit events."
revision = "0012"
down_revision = "0011"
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
    IF EXISTS(SELECT 1 FROM asset_activation_records) OR EXISTS(SELECT 1 FROM asset_operations) OR EXISTS(SELECT 1 FROM asset_command_key_identity)
      OR EXISTS(SELECT 1 FROM business_audit_events WHERE payload->>'action'='asset.maintain')
    THEN RAISE EXCEPTION 'asset_command_downgrade_requires_empty_history' USING ERRCODE='23514'; END IF;
    END $$;
    DROP TABLE asset_activation_records;
    DROP TABLE asset_operations;
    DROP TABLE asset_command_key_identity;
    DROP FUNCTION ct_asset_operation_guard();
    DROP FUNCTION ct_asset_snapshot_matches(jsonb,uuid);
    DROP FUNCTION ct_asset_activation_guard();
    ALTER TABLE business_audit_events DROP CONSTRAINT ck_audit_event_type_v12;
    ALTER TABLE business_audit_events DROP CONSTRAINT ck_audit_identity_v12;
    ALTER TABLE business_audit_events DROP CONSTRAINT ck_audit_outcome_v12;
    """)
    original = Path(__file__).with_name("0010_business_audit.sql").read_text(encoding="utf-8")
    start = original.index("CREATE FUNCTION ct_validate_business_audit()")
    end = original.index("CREATE TRIGGER validate_business_audit", start)
    execute(original[start:end].replace("CREATE FUNCTION", "CREATE OR REPLACE FUNCTION", 1))
    clauses = [
        original.split("event_type text NOT NULL ", 1)[1].split(",\n", 1)[0],
        original.split(" CHECK((event_type='platform.security.denied'", 1)[1].split(",\n CHECK", 1)[
            0
        ],
        original.split(" CHECK((event_type IN", 1)[1].split("\n);", 1)[0],
    ]
    clauses[1] = "CHECK((event_type='platform.security.denied'" + clauses[1]
    clauses[2] = "CHECK((event_type IN" + clauses[2]
    for i, clause in enumerate(clauses):
        execute(
            f"ALTER TABLE business_audit_events ADD CONSTRAINT ck_audit_restored_v10_{i} " + clause
        )
