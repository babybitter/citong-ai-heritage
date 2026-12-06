from alembic import op
from sqlalchemy import text

__doc__ = "Immutable report editions, reviewed source snapshots and idempotent transitions."
revision = "0021"
down_revision = "0020"
branch_labels = None
depends_on = None


def upgrade():
    op.get_bind().execute(
        text("""
    CREATE TABLE reports(id uuid PRIMARY KEY, project_id uuid NOT NULL REFERENCES projects(id),
      code text NOT NULL, current_version bigint NOT NULL CHECK(current_version>0),
      UNIQUE(project_id,id), UNIQUE(project_id,code));
    CREATE TABLE report_versions(project_id uuid NOT NULL,report_id uuid NOT NULL,version bigint NOT NULL CHECK(version>0),
      edition bigint NOT NULL CHECK(edition>0),state text NOT NULL CHECK(state IN ('draft','in_review','reviewed','published')),
      source_review_id uuid NOT NULL,source_review_version bigint NOT NULL,
      snapshot jsonb NOT NULL CHECK(jsonb_typeof(snapshot)='object' AND octet_length(snapshot::text)<=8388608),
      content_digest text NOT NULL CHECK(content_digest ~ '^[a-f0-9]{64}$'),
      predecessor_digest text CHECK(predecessor_digest ~ '^[a-f0-9]{64}$'),
      compiler_actors uuid[] NOT NULL CHECK(cardinality(compiler_actors)>0),reviewer_actor_id uuid REFERENCES actor_subjects(id),
      changed_by_account_id uuid NOT NULL REFERENCES accounts(id), changed_by_actor_id uuid NOT NULL REFERENCES actor_subjects(id),
      reason text NOT NULL CHECK(length(trim(reason))>0), created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
      PRIMARY KEY(project_id,report_id,version), FOREIGN KEY(project_id,report_id) REFERENCES reports(project_id,id),
      FOREIGN KEY(project_id,source_review_id,source_review_version) REFERENCES expert_review_versions(project_id,review_id,version),
      CHECK((state IN ('reviewed','published'))=(reviewer_actor_id IS NOT NULL)));
    ALTER TABLE reports ADD CONSTRAINT fk_report_current FOREIGN KEY(project_id,id,current_version)
      REFERENCES report_versions(project_id,report_id,version) DEFERRABLE INITIALLY DEFERRED;
    CREATE UNIQUE INDEX uq_published_report_edition ON report_versions(project_id,report_id,edition) WHERE state='published';
    CREATE TABLE report_commands(project_id uuid NOT NULL,account_id uuid NOT NULL REFERENCES accounts(id),
      key_digest text NOT NULL,request_digest text NOT NULL,report_id uuid NOT NULL,version bigint NOT NULL,
      PRIMARY KEY(project_id,account_id,key_digest),
      FOREIGN KEY(project_id,report_id,version) REFERENCES report_versions(project_id,report_id,version));
    CREATE TRIGGER immutable_report_versions BEFORE UPDATE OR DELETE ON report_versions FOR EACH ROW EXECUTE FUNCTION ct_observation_history_immutable();
    CREATE TRIGGER immutable_report_commands BEFORE UPDATE OR DELETE ON report_commands FOR EACH ROW EXECUTE FUNCTION ct_observation_history_immutable();
    CREATE TRIGGER immutable_report_versions_truncate BEFORE TRUNCATE ON report_versions FOR EACH STATEMENT EXECUTE FUNCTION ct_observation_history_immutable();
    CREATE TRIGGER immutable_report_commands_truncate BEFORE TRUNCATE ON report_commands FOR EACH STATEMENT EXECUTE FUNCTION ct_observation_history_immutable();
    """)
    )


def downgrade():
    op.get_bind().execute(
        text("""
    DO $$ BEGIN IF EXISTS(SELECT 1 FROM reports) THEN RAISE EXCEPTION 'report_history_present' USING ERRCODE='23514'; END IF; END $$;
    ALTER TABLE reports DROP CONSTRAINT fk_report_current; DROP TABLE report_commands,report_versions,reports;
    """)
    )
