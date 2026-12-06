from alembic import op
from sqlalchemy import text

__doc__ = "Durable background jobs, attempts, fencing, idempotent results, events and outbox."
revision = "0029"
down_revision = "0028"
branch_labels = None
depends_on = None


def upgrade():
    op.get_bind().execute(
        text(
            """
    CREATE TABLE background_jobs (
      id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
      project_id uuid NOT NULL REFERENCES projects(id) ON DELETE RESTRICT,
      operation_id uuid NOT NULL UNIQUE,
      job_kind text NOT NULL CHECK (job_kind ~ '^[a-z][a-z0-9_.-]{1,63}$'),
      required_action text NOT NULL CHECK (required_action ~ '^[a-z][a-z_.]{0,63}$'),
      target_kind text NOT NULL CHECK (target_kind ~ '^[a-z][a-z0-9_]{0,31}$'),
      target_id uuid NOT NULL,
      authority_refs jsonb NOT NULL DEFAULT '[]'::jsonb CHECK (jsonb_typeof(authority_refs) = 'array'),
      expected_versions jsonb NOT NULL DEFAULT '{}'::jsonb CHECK (jsonb_typeof(expected_versions) = 'object'),
      initiator_account_id uuid NOT NULL REFERENCES accounts(id) ON DELETE RESTRICT,
      initiator_actor_id uuid NOT NULL REFERENCES actor_subjects(id) ON DELETE RESTRICT,
      initiator_membership_id uuid NOT NULL,
      authorization_version bigint NOT NULL CHECK (authorization_version >= 1),
      authorization_input_ids uuid[] NOT NULL DEFAULT ARRAY[]::uuid[],
      idempotency_scope_digest text NOT NULL CHECK (idempotency_scope_digest ~ '^[a-f0-9]{64}$'),
      idempotency_key_id text NOT NULL CHECK (idempotency_key_id ~ '^[a-z0-9_-]{1,32}$'),
      idempotency_key_digest text NOT NULL CHECK (idempotency_key_digest ~ '^[a-f0-9]{64}$'),
      input_snapshot jsonb NOT NULL CHECK (jsonb_typeof(input_snapshot) = 'object'),
      input_digest text NOT NULL CHECK (input_digest ~ '^[a-f0-9]{64}$'),
      canonicalization_version text NOT NULL DEFAULT 'T050-v1',
      retry_policy jsonb NOT NULL CHECK (jsonb_typeof(retry_policy) = 'object'),
      status text NOT NULL CHECK (status IN ('queued', 'running', 'succeeded', 'failed', 'cancelled')),
      version bigint NOT NULL DEFAULT 1 CHECK (version >= 1),
      fencing_token bigint NOT NULL DEFAULT 1 CHECK (fencing_token >= 1),
      cancel_generation bigint NOT NULL DEFAULT 0 CHECK (cancel_generation >= 0),
      attempt_count integer NOT NULL DEFAULT 0 CHECK (attempt_count >= 0),
      max_attempts integer NOT NULL CHECK (max_attempts >= 1 AND max_attempts <= 20),
      lease_id uuid,
      lease_until timestamptz,
      claimed_by_worker text,
      available_at timestamptz NOT NULL DEFAULT clock_timestamp(),
      last_run_id uuid,
      last_attempt_id uuid,
      request_id uuid NOT NULL,
      correlation_id uuid NOT NULL,
      last_error_code text,
      last_error_summary text,
      result_summary jsonb CHECK (result_summary IS NULL OR jsonb_typeof(result_summary) = 'object'),
      created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
      updated_at timestamptz NOT NULL DEFAULT clock_timestamp(),
      started_at timestamptz,
      completed_at timestamptz,
      failed_at timestamptz,
      cancelled_at timestamptz,
      cancelled_by_account_id uuid REFERENCES accounts(id) ON DELETE RESTRICT,
      cancel_reason text,
      UNIQUE (project_id, id),
      UNIQUE (project_id, initiator_account_id, job_kind, target_kind, target_id, idempotency_key_digest),
      FOREIGN KEY (project_id, initiator_membership_id, initiator_account_id)
        REFERENCES project_memberships(project_id, id, account_id) ON DELETE RESTRICT,
      CHECK ((lease_id IS NULL) = (lease_until IS NULL)),
      CHECK (status = 'running' OR (lease_id IS NULL AND claimed_by_worker IS NULL)),
      CHECK (status <> 'running' OR (lease_id IS NOT NULL AND lease_until IS NOT NULL AND attempt_count >= 1)),
      CHECK ((status = 'succeeded') = (completed_at IS NOT NULL)),
      CHECK ((status = 'failed') = (failed_at IS NOT NULL)),
      CHECK ((status = 'cancelled') = (cancelled_at IS NOT NULL)),
      CHECK (NOT (completed_at IS NOT NULL AND failed_at IS NOT NULL)),
      CHECK (NOT (completed_at IS NOT NULL AND cancelled_at IS NOT NULL)),
      CHECK (NOT (failed_at IS NOT NULL AND cancelled_at IS NOT NULL))
    );
    CREATE INDEX ix_background_jobs_queue_scan
      ON background_jobs (status, available_at, created_at);
    CREATE INDEX ix_background_jobs_project_created
      ON background_jobs (project_id, created_at DESC, id);

    CREATE TABLE background_job_attempts (
      id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
      project_id uuid NOT NULL,
      job_id uuid NOT NULL,
      attempt_no integer NOT NULL CHECK (attempt_no >= 1),
      run_id uuid NOT NULL UNIQUE,
      fencing_token bigint NOT NULL CHECK (fencing_token >= 1),
      cancel_generation bigint NOT NULL CHECK (cancel_generation >= 0),
      lease_id uuid NOT NULL UNIQUE,
      lease_until timestamptz NOT NULL,
      worker_id text NOT NULL CHECK (length(trim(worker_id)) > 0),
      request_id uuid NOT NULL,
      correlation_id uuid NOT NULL,
      operation_id uuid NOT NULL,
      status text NOT NULL CHECK (status IN ('running', 'succeeded', 'failed', 'abandoned', 'stale_rejected')),
      error_code text,
      started_at timestamptz NOT NULL DEFAULT clock_timestamp(),
      finished_at timestamptz,
      UNIQUE (job_id, attempt_no),
      UNIQUE (job_id, fencing_token),
      FOREIGN KEY (project_id, job_id) REFERENCES background_jobs(project_id, id) ON DELETE RESTRICT,
      CHECK ((status = 'running') = (finished_at IS NULL))
    );

    CREATE TABLE background_job_results (
      job_id uuid PRIMARY KEY,
      project_id uuid NOT NULL,
      operation_id uuid NOT NULL UNIQUE,
      attempt_id uuid NOT NULL REFERENCES background_job_attempts(id) ON DELETE RESTRICT,
      fencing_token bigint NOT NULL CHECK (fencing_token >= 1),
      result_key text NOT NULL CHECK (length(trim(result_key)) > 0),
      result_digest text NOT NULL CHECK (result_digest ~ '^[a-f0-9]{64}$'),
      result_payload jsonb NOT NULL CHECK (jsonb_typeof(result_payload) = 'object'),
      created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
      UNIQUE (project_id, result_key),
      FOREIGN KEY (project_id, job_id) REFERENCES background_jobs(project_id, id) ON DELETE RESTRICT
    );
    CREATE TRIGGER immutable_background_job_results
      BEFORE UPDATE OR DELETE ON background_job_results
      FOR EACH ROW EXECUTE FUNCTION ct_observation_history_immutable();
    CREATE TRIGGER immutable_background_job_results_truncate
      BEFORE TRUNCATE ON background_job_results
      FOR EACH STATEMENT EXECUTE FUNCTION ct_observation_history_immutable();

    CREATE TABLE background_job_events (
      id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
      seq bigint GENERATED ALWAYS AS IDENTITY UNIQUE,
      project_id uuid NOT NULL,
      job_id uuid NOT NULL,
      event_type text NOT NULL CHECK (
        event_type IN (
          'queued',
          'running',
          'retry_scheduled',
          'lease_expired',
          'stale_rejected',
          'succeeded',
          'failed',
          'cancelled',
          'manual_retry_queued'
        )
      ),
      job_status text NOT NULL CHECK (job_status IN ('queued', 'running', 'succeeded', 'failed', 'cancelled')),
      job_version bigint NOT NULL CHECK (job_version >= 1),
      fencing_token bigint NOT NULL CHECK (fencing_token >= 1),
      attempt_no integer NOT NULL CHECK (attempt_no >= 0),
      run_id uuid,
      attempt_id uuid,
      request_id uuid NOT NULL,
      correlation_id uuid NOT NULL,
      operation_id uuid NOT NULL,
      actor_account_id uuid REFERENCES accounts(id) ON DELETE RESTRICT,
      reason_code text,
      detail jsonb NOT NULL DEFAULT '{}'::jsonb CHECK (jsonb_typeof(detail) = 'object'),
      occurred_at timestamptz NOT NULL DEFAULT clock_timestamp(),
      FOREIGN KEY (project_id, job_id) REFERENCES background_jobs(project_id, id) ON DELETE RESTRICT
    );
    CREATE INDEX ix_background_job_events_job_seq
      ON background_job_events (job_id, seq);
    CREATE TRIGGER immutable_background_job_events
      BEFORE UPDATE OR DELETE ON background_job_events
      FOR EACH ROW EXECUTE FUNCTION ct_observation_history_immutable();
    CREATE TRIGGER immutable_background_job_events_truncate
      BEFORE TRUNCATE ON background_job_events
      FOR EACH STATEMENT EXECUTE FUNCTION ct_observation_history_immutable();

    CREATE TABLE background_job_outbox (
      id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
      seq bigint GENERATED ALWAYS AS IDENTITY UNIQUE,
      project_id uuid NOT NULL,
      job_id uuid NOT NULL,
      queue_name text NOT NULL CHECK (length(trim(queue_name)) > 0),
      envelope jsonb NOT NULL CHECK (jsonb_typeof(envelope) = 'object'),
      available_at timestamptz NOT NULL DEFAULT clock_timestamp(),
      published_at timestamptz,
      publish_attempts integer NOT NULL DEFAULT 0 CHECK (publish_attempts >= 0),
      last_error_code text,
      created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
      FOREIGN KEY (project_id, job_id) REFERENCES background_jobs(project_id, id) ON DELETE RESTRICT
    );
    CREATE INDEX ix_background_job_outbox_pending
      ON background_job_outbox (available_at, seq) WHERE published_at IS NULL;

    CREATE TABLE background_job_command_keys (
      id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
      project_id uuid NOT NULL,
      job_id uuid NOT NULL,
      account_id uuid NOT NULL REFERENCES accounts(id) ON DELETE RESTRICT,
      actor_id uuid NOT NULL REFERENCES actor_subjects(id) ON DELETE RESTRICT,
      action text NOT NULL CHECK (action IN ('cancel', 'retry')),
      key_digest text NOT NULL CHECK (key_digest ~ '^[a-f0-9]{64}$'),
      fingerprint text NOT NULL CHECK (fingerprint ~ '^[a-f0-9]{64}$'),
      event_id uuid NOT NULL REFERENCES background_job_events(id) ON DELETE RESTRICT,
      created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
      UNIQUE (project_id, account_id, actor_id, job_id, action, key_digest),
      FOREIGN KEY (project_id, job_id) REFERENCES background_jobs(project_id, id) ON DELETE RESTRICT
    );
    CREATE TRIGGER immutable_background_job_command_keys
      BEFORE UPDATE OR DELETE ON background_job_command_keys
      FOR EACH ROW EXECUTE FUNCTION ct_observation_history_immutable();
    CREATE TRIGGER immutable_background_job_command_keys_truncate
      BEFORE TRUNCATE ON background_job_command_keys
      FOR EACH STATEMENT EXECUTE FUNCTION ct_observation_history_immutable();
    """
        )
    )


def downgrade():
    op.get_bind().execute(
        text(
            """
    DO $$ BEGIN
      IF EXISTS (SELECT 1 FROM background_jobs) THEN
        RAISE EXCEPTION 'background_jobs_history_present' USING ERRCODE='23514';
      END IF;
    END $$;
    DROP TABLE
      background_job_command_keys,
      background_job_outbox,
      background_job_events,
      background_job_results,
      background_job_attempts,
      background_jobs;
    """
        )
    )
