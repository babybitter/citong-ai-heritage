from pathlib import Path

from alembic import op
from sqlalchemy import text

__doc__ = "Idempotent personal inbox projection, separate from domain command commits."
revision = "0020"
down_revision = "0019"
branch_labels = None
depends_on = None


def upgrade():
    op.get_bind().execute(text(Path(__file__).with_suffix(".sql").read_text(encoding="utf8")))


def downgrade():
    op.get_bind().execute(
        text("""
        DO $$ BEGIN
          IF EXISTS (SELECT 1 FROM personal_notices) THEN
            RAISE EXCEPTION 'inbox_history_present' USING ERRCODE='23514';
          END IF;
        END $$;
        DROP VIEW personal_work_items, personal_notice_sources;
        DROP TABLE personal_notices;
    """)
    )
