from alembic import op
from sqlalchemy import text

__doc__ = "Bind manual annotation publications to exact reviewed source and immutable snapshots."
revision = "0018"
down_revision = "0017"
branch_labels = None
depends_on = None


def upgrade():
    op.get_bind().execute(
        text("""
    CREATE TABLE review_annotation_publications (
      project_id uuid NOT NULL,
      review_id uuid NOT NULL, review_version bigint NOT NULL,
      observation_id uuid NOT NULL, observation_version bigint NOT NULL,
      source_snapshot_id uuid NOT NULL, original_file_id uuid NOT NULL,
      annotation_version_id uuid NOT NULL, snapshot_id uuid NOT NULL,
      account_id uuid NOT NULL REFERENCES accounts(id),
      key_digest text NOT NULL CHECK(key_digest ~ '^[a-f0-9]{64}$'),
      request_digest text NOT NULL CHECK(request_digest ~ '^[a-f0-9]{64}$'),
      PRIMARY KEY(project_id, annotation_version_id),
      UNIQUE(project_id, account_id, key_digest),
      UNIQUE(project_id, snapshot_id),
      FOREIGN KEY(project_id,review_id,review_version) REFERENCES expert_review_versions(project_id,review_id,version),
      FOREIGN KEY(project_id,observation_id,observation_version) REFERENCES observation_versions(project_id,observation_id,version),
      FOREIGN KEY(project_id,source_snapshot_id) REFERENCES evidence_snapshots(project_id,id),
      FOREIGN KEY(project_id,original_file_id) REFERENCES evidence_files(project_id,id),
      FOREIGN KEY(project_id,snapshot_id,annotation_version_id) REFERENCES evidence_snapshot_annotations(project_id,snapshot_id,annotation_version_id)
    );
    CREATE INDEX ix_review_annotation_source ON review_annotation_publications
      (project_id,review_id,source_snapshot_id,original_file_id,review_version);
    CREATE TRIGGER immutable_review_annotation_publications BEFORE UPDATE OR DELETE ON review_annotation_publications
      FOR EACH ROW EXECUTE FUNCTION ct_observation_history_immutable();
    CREATE TRIGGER immutable_review_annotation_publications_truncate BEFORE TRUNCATE ON review_annotation_publications
      FOR EACH STATEMENT EXECUTE FUNCTION ct_observation_history_immutable();
    """)
    )


def downgrade():
    op.get_bind().execute(
        text("""
    DO $$ BEGIN
      IF EXISTS (SELECT 1 FROM review_annotation_publications) THEN
        RAISE EXCEPTION 'annotation_downgrade_requires_empty_history' USING ERRCODE='23514';
      END IF;
    END $$;
    DROP TABLE review_annotation_publications;
    """)
    )
