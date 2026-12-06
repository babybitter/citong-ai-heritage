from alembic import op
from sqlalchemy import text

__doc__ = "Synchronous periodic report batches retain inspection coverage input and each item result separately."
revision = "0026"
down_revision = "0025"
branch_labels = None
depends_on = None


def upgrade():
    op.get_bind().execute(
        text("""
    CREATE TABLE periodic_report_batches (
      id uuid PRIMARY KEY, project_id uuid NOT NULL REFERENCES projects(id), account_id uuid NOT NULL REFERENCES accounts(id),
      template text NOT NULL CHECK(template IN ('daily','periodic')), window_start timestamptz NOT NULL,window_end timestamptz NOT NULL,
      key_digest text NOT NULL,request_digest text NOT NULL,statistics jsonb NOT NULL CHECK(jsonb_typeof(statistics)='object'),
      metrics_digest text NOT NULL CHECK(metrics_digest ~ '^[a-f0-9]{64}$'), created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
      UNIQUE(project_id,id),UNIQUE(project_id,account_id,key_digest),CHECK(window_start<window_end));
    CREATE TABLE periodic_report_items(project_id uuid NOT NULL,batch_id uuid NOT NULL,ordinal int NOT NULL CHECK(ordinal>0),
      review_id uuid NOT NULL,review_version bigint NOT NULL CHECK(review_version>0),
      state text NOT NULL CHECK(state IN ('pending','succeeded','failed')),error_code text,
      report_id uuid,report_version bigint,PRIMARY KEY(project_id,batch_id,ordinal),
      UNIQUE(project_id,batch_id,review_id), FOREIGN KEY(project_id,batch_id) REFERENCES periodic_report_batches(project_id,id),
      FOREIGN KEY(project_id,report_id,report_version) REFERENCES report_versions(project_id,report_id,version),
      CHECK((state='succeeded')=(report_id IS NOT NULL AND report_version IS NOT NULL)),
      CHECK((state='failed')=(error_code IS NOT NULL)));
    CREATE TRIGGER immutable_periodic_report_batches BEFORE UPDATE OR DELETE ON periodic_report_batches FOR EACH ROW EXECUTE FUNCTION ct_observation_history_immutable();
    CREATE TRIGGER immutable_periodic_report_batches_truncate BEFORE TRUNCATE ON periodic_report_batches FOR EACH STATEMENT EXECUTE FUNCTION ct_observation_history_immutable();
    """)
    )


def downgrade():
    op.get_bind().execute(
        text("""
    DO $$ BEGIN IF EXISTS(SELECT 1 FROM periodic_report_batches) THEN RAISE EXCEPTION 'periodic_report_history_present' USING ERRCODE='23514'; END IF; END $$;
    DROP TABLE periodic_report_items,periodic_report_batches;
    """)
    )
