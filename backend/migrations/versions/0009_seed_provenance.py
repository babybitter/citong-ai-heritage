"""T041 project source metadata and immutable seed receipts; no data is seeded."""

from pathlib import Path

from alembic import op
from sqlalchemy import text

revision = "0009"
down_revision = "0008"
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
    # Never silently drop retained origin/receipt evidence from a populated target.
    op.get_bind().execute(
        text(
            "DO $$ BEGIN IF EXISTS (SELECT 1 FROM project_source_metadata) OR "
            "EXISTS (SELECT 1 FROM seed_import_receipts) THEN "
            "RAISE EXCEPTION 'seed_provenance_downgrade_requires_empty_tables' "
            "USING ERRCODE='23514'; END IF; END $$"
        )
    )
    op.drop_table("seed_import_receipts")
    op.drop_table("project_source_metadata")
    op.get_bind().execute(text("DROP FUNCTION ct_seed_receipt_hash()"))
    op.get_bind().execute(text("DROP FUNCTION ct_keep_seed_provenance()"))
