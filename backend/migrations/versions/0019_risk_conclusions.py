from pathlib import Path

from alembic import op
from sqlalchemy import text

__doc__ = "Separate immutable machine-run facts and explicit signed human risk opinions."
revision = "0019"
down_revision = "0018"
branch_labels = None
depends_on = None


def upgrade():
    connection = op.get_bind()
    schema = connection.dialect.identifier_preparer.quote_schema(
        op.get_context().config.attributes["schema"]
    )
    sql = (
        Path(__file__)
        .with_suffix(".sql")
        .read_text(encoding="utf8")
        .replace("SET search_path FROM CURRENT", f"SET search_path = pg_catalog, {schema}, pg_temp")
    )
    connection.execute(text(sql))


def downgrade():
    op.get_bind().execute(
        text("""
    DO $$ BEGIN IF EXISTS(SELECT 1 FROM human_risk_opinions) OR EXISTS(SELECT 1 FROM risk_model_runs)
    THEN RAISE EXCEPTION 'risk_downgrade_requires_empty_history' USING ERRCODE='23514'; END IF; END $$;
    DROP TABLE human_risk_opinions,risk_model_runs;
    DROP FUNCTION ct_human_risk_source();
    DROP FUNCTION ct_risk_model_source();
    """)
    )
