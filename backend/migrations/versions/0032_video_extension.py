from alembic import op
from sqlalchemy import text

__doc__ = "Optional video asset, frame candidate, and immutable selection tables."
revision = "0032"
down_revision = "0031"
branch_labels = None
depends_on = None


def upgrade():
    op.get_bind().execute(
        text(
            """
    CREATE TABLE video_assets (
      id uuid PRIMARY KEY,
      project_id uuid NOT NULL REFERENCES projects(id) ON DELETE RESTRICT,
      point_id uuid NOT NULL,
      point_version bigint NOT NULL,
      execution_id uuid REFERENCES inspection_executions(id) ON DELETE RESTRICT,
      filename text NOT NULL,
      media_type text NOT NULL CHECK (media_type IN ('video/mp4', 'video/quicktime')),
      byte_length bigint NOT NULL CHECK (byte_length >= 1),
      sha256 text NOT NULL CHECK (sha256 ~ '^[a-f0-9]{64}$'),
      source_kind text NOT NULL CHECK (
        source_kind IN ('field_record', 'user_provided', 'generated_fixture')
      ),
      source_reference text NOT NULL,
      duration_seconds double precision,
      width integer,
      height integer,
      codec_name text,
      r_frame_rate text,
      avg_frame_rate text,
      is_vfr boolean,
      status text NOT NULL CHECK (
        status IN ('registered', 'staged', 'extracting', 'extracted', 'failed', 'cancelled')
      ),
      version bigint NOT NULL DEFAULT 1 CHECK (version >= 1),
      extraction_generation integer NOT NULL DEFAULT 0 CHECK (extraction_generation >= 0),
      active_job_id uuid UNIQUE REFERENCES background_jobs(id) ON DELETE RESTRICT,
      extraction_params jsonb NOT NULL DEFAULT '{}'::jsonb CHECK (
        jsonb_typeof(extraction_params) = 'object'
      ),
      last_error_code text,
      created_by_account_id uuid NOT NULL REFERENCES accounts(id) ON DELETE RESTRICT,
      created_by_actor_id uuid NOT NULL REFERENCES actor_subjects(id) ON DELETE RESTRICT,
      key_digest text NOT NULL CHECK (key_digest ~ '^[a-f0-9]{64}$'),
      input_digest text NOT NULL CHECK (input_digest ~ '^[a-f0-9]{64}$'),
      created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
      updated_at timestamptz NOT NULL DEFAULT clock_timestamp(),
      UNIQUE (project_id, id),
      UNIQUE (project_id, created_by_account_id, key_digest),
      FOREIGN KEY (project_id, point_id, point_version)
        REFERENCES heritage_asset_versions(project_id, asset_id, version) ON DELETE RESTRICT
    );
    CREATE INDEX ix_video_assets_project_created
      ON video_assets (project_id, created_at ASC, id ASC);

    CREATE TABLE video_frame_candidates (
      id uuid PRIMARY KEY,
      project_id uuid NOT NULL,
      video_id uuid NOT NULL,
      extraction_generation integer NOT NULL CHECK (extraction_generation >= 1),
      job_id uuid NOT NULL REFERENCES background_jobs(id) ON DELETE RESTRICT,
      frame_index integer NOT NULL CHECK (frame_index >= 1),
      timestamp_ms bigint NOT NULL CHECK (timestamp_ms >= 0),
      pts_seconds double precision NOT NULL,
      media_type text NOT NULL CHECK (media_type = 'image/png'),
      width integer NOT NULL CHECK (width >= 1),
      height integer NOT NULL CHECK (height >= 1),
      byte_length bigint NOT NULL CHECK (byte_length >= 1),
      frame_sha256 text NOT NULL CHECK (frame_sha256 ~ '^[a-f0-9]{64}$'),
      object_key text NOT NULL,
      extraction_params jsonb NOT NULL CHECK (jsonb_typeof(extraction_params) = 'object'),
      series_id text NOT NULL,
      sample_group_key text NOT NULL,
      status text NOT NULL CHECK (status IN ('candidate', 'selected', 'discarded')),
      created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
      UNIQUE (project_id, id),
      UNIQUE (project_id, video_id, extraction_generation, frame_index),
      FOREIGN KEY (project_id, video_id)
        REFERENCES video_assets(project_id, id) ON DELETE RESTRICT
    );
    CREATE INDEX ix_video_frame_candidates_lookup
      ON video_frame_candidates (project_id, video_id, status, frame_index ASC);

    CREATE TABLE video_frame_selections (
      id uuid PRIMARY KEY,
      project_id uuid NOT NULL,
      video_id uuid NOT NULL,
      frame_id uuid NOT NULL,
      point_id uuid NOT NULL,
      execution_id uuid REFERENCES inspection_executions(id) ON DELETE RESTRICT,
      observation_id uuid REFERENCES observations(id) ON DELETE RESTRICT,
      series_id text NOT NULL,
      sample_group_key text NOT NULL,
      frame_sha256 text NOT NULL CHECK (frame_sha256 ~ '^[a-f0-9]{64}$'),
      timestamp_ms bigint NOT NULL,
      extraction_params jsonb NOT NULL CHECK (jsonb_typeof(extraction_params) = 'object'),
      selected_by_account_id uuid NOT NULL REFERENCES accounts(id) ON DELETE RESTRICT,
      selected_by_actor_id uuid NOT NULL REFERENCES actor_subjects(id) ON DELETE RESTRICT,
      reason text NOT NULL CHECK (length(trim(reason)) > 0),
      selected_at timestamptz NOT NULL DEFAULT clock_timestamp(),
      UNIQUE (project_id, frame_id),
      FOREIGN KEY (project_id, video_id)
        REFERENCES video_assets(project_id, id) ON DELETE RESTRICT,
      FOREIGN KEY (project_id, frame_id)
        REFERENCES video_frame_candidates(project_id, id) ON DELETE RESTRICT
    );
    CREATE INDEX ix_video_frame_selections_point
      ON video_frame_selections (project_id, point_id, selected_at ASC, id ASC);
    CREATE TRIGGER immutable_video_frame_selections
      BEFORE UPDATE OR DELETE ON video_frame_selections
      FOR EACH ROW EXECUTE FUNCTION ct_observation_history_immutable();
    CREATE TRIGGER immutable_video_frame_selections_truncate
      BEFORE TRUNCATE ON video_frame_selections
      FOR EACH STATEMENT EXECUTE FUNCTION ct_observation_history_immutable();

    CREATE TABLE video_command_keys (
      id uuid PRIMARY KEY,
      project_id uuid NOT NULL,
      video_id uuid NOT NULL,
      account_id uuid NOT NULL REFERENCES accounts(id) ON DELETE RESTRICT,
      actor_id uuid NOT NULL REFERENCES actor_subjects(id) ON DELETE RESTRICT,
      action text NOT NULL CHECK (action IN ('extract', 'select', 'cancel')),
      key_digest text NOT NULL CHECK (key_digest ~ '^[a-f0-9]{64}$'),
      fingerprint text NOT NULL CHECK (fingerprint ~ '^[a-f0-9]{64}$'),
      response_payload jsonb NOT NULL CHECK (jsonb_typeof(response_payload) = 'object'),
      created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
      UNIQUE (project_id, account_id, actor_id, video_id, action, key_digest),
      FOREIGN KEY (project_id, video_id)
        REFERENCES video_assets(project_id, id) ON DELETE RESTRICT
    );
    CREATE TRIGGER immutable_video_command_keys
      BEFORE UPDATE OR DELETE ON video_command_keys
      FOR EACH ROW EXECUTE FUNCTION ct_observation_history_immutable();
    CREATE TRIGGER immutable_video_command_keys_truncate
      BEFORE TRUNCATE ON video_command_keys
      FOR EACH STATEMENT EXECUTE FUNCTION ct_observation_history_immutable();
    """
        )
    )


def downgrade():
    op.get_bind().execute(
        text(
            """
    DO $$ BEGIN
      IF EXISTS (SELECT 1 FROM video_assets) OR EXISTS (SELECT 1 FROM video_frame_selections) THEN
        RAISE EXCEPTION 'video_extension_history_present' USING ERRCODE='23514';
      END IF;
    END $$;
    DROP TABLE video_command_keys;
    DROP TABLE video_frame_selections;
    DROP TABLE video_frame_candidates;
    DROP TABLE video_assets;
    """
        )
    )
