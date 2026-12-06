from alembic import op
from sqlalchemy import text

__doc__ = "Keep confirmed two-point measurements attached to the exact reviewed evidence."
revision = "0028"
down_revision = "0027"
branch_labels = None
depends_on = None


def upgrade():
    op.get_bind().execute(
        text("""
        CREATE TABLE review_measurements (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(), project_id uuid NOT NULL,
            review_id uuid NOT NULL, review_version bigint NOT NULL,
            observation_id uuid NOT NULL, observation_version bigint NOT NULL,
            source_snapshot_id uuid NOT NULL, original_file_id uuid NOT NULL,
            working_file_id uuid NOT NULL, coordinate_space_id uuid NOT NULL,
            account_id uuid NOT NULL REFERENCES accounts(id),
            created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
            key_digest text NOT NULL CHECK(key_digest ~ '^[0-9a-f]{64}$'),
            request_digest text NOT NULL CHECK(request_digest ~ '^[0-9a-f]{64}$'),
            result jsonb NOT NULL CHECK(jsonb_typeof(result)='object'),
            UNIQUE(project_id,account_id,key_digest),
            FOREIGN KEY(project_id,review_id,review_version)
                REFERENCES expert_review_versions(project_id,review_id,version),
            FOREIGN KEY(project_id,observation_id,observation_version)
                REFERENCES observation_versions(project_id,observation_id,version),
            FOREIGN KEY(project_id,source_snapshot_id,original_file_id)
                REFERENCES evidence_snapshot_files(project_id,snapshot_id,file_id),
            FOREIGN KEY(project_id,coordinate_space_id,working_file_id)
                REFERENCES evidence_coordinate_spaces(project_id,id,working_image_id)
        );
        CREATE INDEX ix_review_measurements_source ON review_measurements
            (project_id,review_id,observation_id,observation_version,source_snapshot_id,review_version);
        CREATE TRIGGER immutable_review_measurements BEFORE UPDATE OR DELETE ON review_measurements
            FOR EACH ROW EXECUTE FUNCTION ct_observation_history_immutable();
        CREATE TRIGGER immutable_review_measurements_truncate BEFORE TRUNCATE ON review_measurements
            FOR EACH STATEMENT EXECUTE FUNCTION ct_observation_history_immutable();
    """)
    )


def downgrade():
    op.get_bind().execute(
        text("""
        DO $$ BEGIN
            IF EXISTS(SELECT 1 FROM review_measurements) THEN
                RAISE EXCEPTION 'measurement_downgrade_requires_empty_history' USING ERRCODE='23514';
            END IF;
        END $$;
        DROP TABLE review_measurements;
    """)
    )
