from alembic import op
from sqlalchemy import text

__doc__ = "Keep the importance of a project announcement on each immutable edition."
revision = "0037"
down_revision = "0036"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""ALTER TABLE project_announcement_versions
        ADD COLUMN importance text NOT NULL DEFAULT 'normal'
        CHECK (importance IN ('normal','important','urgent'))""")
    op.execute("""CREATE OR REPLACE VIEW current_project_announcements AS
        SELECT DISTINCT ON(project_id,id) * FROM project_announcement_versions
        ORDER BY project_id,id,version DESC""")


def downgrade():
    if op.get_bind().scalar(
        text(
            "SELECT EXISTS(SELECT 1 FROM project_announcement_versions WHERE importance <> 'normal')"
        )
    ):
        raise ValueError("announcement_importance_history_present")
    op.execute("DROP VIEW current_project_announcements")
    op.execute("ALTER TABLE project_announcement_versions DROP COLUMN importance")
    op.execute("""CREATE VIEW current_project_announcements AS
        SELECT DISTINCT ON(project_id,id) * FROM project_announcement_versions
        ORDER BY project_id,id,version DESC""")
