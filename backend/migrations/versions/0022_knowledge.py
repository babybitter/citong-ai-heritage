from pathlib import Path

from alembic import op
from sqlalchemy import text

__doc__ = "Immutable knowledge sources, exact fragments and append-only publication events."
revision = "0022"
down_revision = "0021"
branch_labels = None
depends_on = None


def upgrade():
    connection = op.get_bind()
    schema = op.get_context().config.attributes["schema"]
    quoted = connection.dialect.identifier_preparer.quote_schema(schema)
    raw = Path(__file__).with_suffix(".sql").read_text(encoding="utf-8")
    connection.execute(
        text(
            raw.replace(
                "SET search_path FROM CURRENT", f"SET search_path = pg_catalog, {quoted}, pg_temp"
            )
        )
    )


def downgrade():
    op.get_bind().execute(
        text("""
        DO $$ BEGIN IF EXISTS(SELECT 1 FROM knowledge_documents) THEN
        RAISE EXCEPTION 'knowledge_history_present' USING ERRCODE='23514'; END IF; END $$;
        ALTER TABLE knowledge_documents DROP CONSTRAINT fk_knowledge_head;
        DROP FUNCTION ct_knowledge_event_guard() CASCADE;
        DROP FUNCTION ct_knowledge_fragment_guard() CASCADE;
        DROP TABLE knowledge_events,knowledge_fragments,knowledge_editions,knowledge_documents;
        DROP FUNCTION ct_knowledge_head_guard();
    """)
    )
