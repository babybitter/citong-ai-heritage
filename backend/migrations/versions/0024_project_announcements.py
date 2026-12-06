from alembic import op
from sqlalchemy import text

__doc__ = "Project announcement history and optional announcement preferences."
revision = "0024"
down_revision = "0023"
branch_labels = None
depends_on = None


def upgrade():
    op.get_bind().execute(
        text("""
    CREATE TABLE project_announcement_versions(
      project_id uuid NOT NULL REFERENCES projects(id), id uuid NOT NULL, version bigint NOT NULL CHECK(version>0),
      title text NOT NULL CHECK(length(btrim(title)) BETWEEN 1 AND 160),
      body text NOT NULL CHECK(length(btrim(body)) BETWEEN 1 AND 12000), audience text[] NOT NULL CHECK(cardinality(audience)>0),
      state text NOT NULL CHECK(state IN ('draft','published','withdrawn')), expires_at timestamptz,
      document_id uuid, document_version bigint, actor uuid NOT NULL REFERENCES accounts(id), occurred_at timestamptz NOT NULL,
      request_id uuid NOT NULL, request_hash text NOT NULL, PRIMARY KEY(project_id,id,version),
      UNIQUE(project_id,actor,request_id), CHECK((document_id IS NULL)=(document_version IS NULL)),
      FOREIGN KEY(project_id,document_id,document_version) REFERENCES knowledge_editions(project_id,document_id,version)
    );
    CREATE VIEW current_project_announcements AS SELECT DISTINCT ON(project_id,id) *
      FROM project_announcement_versions ORDER BY project_id,id,version DESC;
    CREATE TABLE personal_notice_preferences(project_id uuid NOT NULL REFERENCES projects(id),account_id uuid NOT NULL REFERENCES accounts(id),
      show_announcements boolean NOT NULL,PRIMARY KEY(project_id,account_id));
    """)
    )


def downgrade():
    op.get_bind().execute(
        text("""
    DO $$ BEGIN IF EXISTS(SELECT 1 FROM project_announcement_versions) OR EXISTS(SELECT 1 FROM personal_notice_preferences)
      THEN RAISE EXCEPTION 'announcement_history_present' USING ERRCODE='23514'; END IF; END $$;
    DROP VIEW current_project_announcements;
    DROP TABLE personal_notice_preferences, project_announcement_versions;
    """)
    )
