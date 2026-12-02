"""T039 immutable business events and explicitly granted audit metadata access."""

from pathlib import Path

from alembic import op
from sqlalchemy import text

revision = "0010"
down_revision = "0009"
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
    op.get_bind().execute(
        text("""
        DO $$ BEGIN
        IF EXISTS (SELECT 1 FROM business_audit_events)
          OR EXISTS (SELECT 1 FROM membership_authorization_versions WHERE 'audit.read'=ANY(explicit_actions))
          OR EXISTS (SELECT 1 FROM resource_authorizations WHERE 'audit.read'=ANY(allowed_actions))
        THEN RAISE EXCEPTION 'audit_downgrade_requires_empty_history' USING ERRCODE='23514'; END IF;
        END $$;
    """)
    )
    op.drop_table("business_audit_events")
    op.get_bind().execute(text("DROP FUNCTION ct_validate_business_audit()"))
    op.get_bind().execute(text("DROP FUNCTION ct_business_audit_immutable()"))
    # Removing an unused vocabulary item restores the exact previous constraints.
    op.get_bind().execute(
        text("""
        ALTER TABLE membership_authorization_versions DROP CONSTRAINT ck_membership_explicit_actions;
        ALTER TABLE membership_authorization_versions ADD CONSTRAINT ck_membership_explicit_actions
        CHECK(ct_unique_known_values(explicit_actions,ARRAY['capture.execute','evidence.download','evidence.export','asset.maintain','sop.draft','sop.publish','knowledge.publish','report.draft','report.publish'],true));
        ALTER TABLE resource_authorizations DROP CONSTRAINT ck_resource_authorization_actions_v10;
    """)
    )
    original = Path(__file__).with_name("0007_authorization_inputs.sql").read_text(encoding="utf-8")
    start = original.index(
        "CHECK (ct_unique_known_values(allowed_actions",
        original.index("CREATE TABLE resource_authorizations"),
    )
    clause = original[start : original.index("\n", start)].rstrip().removesuffix(",")
    op.get_bind().execute(
        text(
            "ALTER TABLE resource_authorizations ADD CONSTRAINT ck_resource_authorization_actions_v7 "
            + clause
        )
    )
