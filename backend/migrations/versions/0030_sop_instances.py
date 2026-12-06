from alembic import op
from sqlalchemy import text

__doc__ = "Recoverable SOP instance runtime tables, frozen pins, steps, and immutable events."
revision = "0030"
down_revision = "0029"
branch_labels = None
depends_on = None


def upgrade():
    op.get_bind().execute(
        text(
            """
    CREATE TABLE sop_instances (
      id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
      project_id uuid NOT NULL REFERENCES projects(id) ON DELETE RESTRICT,
      operation_id uuid NOT NULL UNIQUE,
      template_id uuid NOT NULL,
      template_revision bigint NOT NULL CHECK (template_revision >= 1),
      template_content_digest text NOT NULL CHECK (template_content_digest ~ '^[a-f0-9]{64}$'),
      frozen_definition jsonb NOT NULL CHECK (jsonb_typeof(frozen_definition) = 'object'),
      frozen_rule_versions jsonb NOT NULL CHECK (jsonb_typeof(frozen_rule_versions) = 'object'),
      subject_kind text NOT NULL CHECK (subject_kind IN ('inspection', 'observation', 'followup', 'condition')),
      subject_id uuid NOT NULL,
      subject_version bigint NOT NULL CHECK (subject_version >= 1),
      status text NOT NULL CHECK (
        status IN ('running', 'waiting_human', 'paused', 'failed', 'completed', 'cancelled', 'escalated')
      ),
      current_step_id text NOT NULL CHECK (length(trim(current_step_id)) > 0),
      step_generation bigint NOT NULL DEFAULT 1 CHECK (step_generation >= 1),
      version bigint NOT NULL DEFAULT 1 CHECK (version >= 1),
      terminal_outcome text CHECK (
        terminal_outcome IS NULL OR terminal_outcome IN ('finished', 'returned', 'blocked', 'escalated')
      ),
      resume_step_id text,
      active_job_id uuid REFERENCES background_jobs(id) ON DELETE RESTRICT,
      last_error_code text,
      failure_reason text,
      escalation_reason text,
      cancel_reason text,
      created_by_account_id uuid NOT NULL REFERENCES accounts(id) ON DELETE RESTRICT,
      created_by_actor_id uuid NOT NULL REFERENCES actor_subjects(id) ON DELETE RESTRICT,
      key_digest text NOT NULL CHECK (key_digest ~ '^[a-f0-9]{64}$'),
      input_digest text NOT NULL CHECK (input_digest ~ '^[a-f0-9]{64}$'),
      created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
      updated_at timestamptz NOT NULL DEFAULT clock_timestamp(),
      UNIQUE (project_id, id),
      UNIQUE (project_id, created_by_account_id, template_id, subject_kind, subject_id, key_digest),
      FOREIGN KEY (project_id, id) REFERENCES sop_instance_bindings(project_id, instance_id) ON DELETE RESTRICT,
      FOREIGN KEY (project_id, template_id, template_revision)
        REFERENCES sop_template_definitions(project_id, template_id, revision) ON DELETE RESTRICT
    );
    CREATE INDEX ix_sop_instances_project_updated
      ON sop_instances (project_id, updated_at DESC, id);

    CREATE FUNCTION ct_sop_instance_pin_immutable() RETURNS trigger
      LANGUAGE plpgsql SET search_path FROM CURRENT AS $$
    BEGIN
      IF NOT EXISTS (
        SELECT 1 FROM sop_instance_bindings b
        WHERE b.project_id = NEW.project_id
          AND b.instance_id = NEW.id
          AND b.template_id = NEW.template_id
          AND b.revision = NEW.template_revision
      ) THEN
        RAISE EXCEPTION 'sop_instance_pin_missing' USING ERRCODE = '23514';
      END IF;
      IF TG_OP = 'UPDATE' THEN
        IF (
          OLD.project_id,
          OLD.id,
          OLD.template_id,
          OLD.template_revision,
          OLD.template_content_digest,
          OLD.frozen_definition,
          OLD.frozen_rule_versions,
          OLD.subject_kind,
          OLD.subject_id,
          OLD.subject_version,
          OLD.operation_id
        ) IS DISTINCT FROM (
          NEW.project_id,
          NEW.id,
          NEW.template_id,
          NEW.template_revision,
          NEW.template_content_digest,
          NEW.frozen_definition,
          NEW.frozen_rule_versions,
          NEW.subject_kind,
          NEW.subject_id,
          NEW.subject_version,
          NEW.operation_id
        ) THEN
          RAISE EXCEPTION 'sop_instance_frozen_version_immutable' USING ERRCODE = '23514';
        END IF;
        IF NEW.version <> OLD.version + 1 THEN
          RAISE EXCEPTION 'sop_instance_version_cas_required' USING ERRCODE = '23514';
        END IF;
      END IF;
      RETURN NEW;
    END;
    $$;
    CREATE TRIGGER sop_instance_pin_immutable
      BEFORE INSERT OR UPDATE ON sop_instances
      FOR EACH ROW EXECUTE FUNCTION ct_sop_instance_pin_immutable();

    CREATE TABLE sop_instance_steps (
      id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
      project_id uuid NOT NULL,
      instance_id uuid NOT NULL,
      step_generation bigint NOT NULL CHECK (step_generation >= 1),
      step_id text NOT NULL CHECK (length(trim(step_id)) > 0),
      step_kind text NOT NULL CHECK (step_kind IN ('work', 'check', 'expert_review', 'end')),
      step_owner text NOT NULL CHECK (step_owner IN ('inspector', 'system', 'expert', 'manager')),
      status text NOT NULL CHECK (
        status IN ('pending', 'running', 'waiting_human', 'paused', 'completed', 'failed', 'cancelled', 'escalated')
      ),
      check_job_id uuid UNIQUE REFERENCES background_jobs(id) ON DELETE RESTRICT,
      required_evidence text[] NOT NULL DEFAULT ARRAY[]::text[],
      submitted_facts jsonb CHECK (submitted_facts IS NULL OR jsonb_typeof(submitted_facts) = 'object'),
      evidence_refs jsonb NOT NULL DEFAULT '[]'::jsonb CHECK (jsonb_typeof(evidence_refs) = 'array'),
      assignee_account_id uuid REFERENCES accounts(id) ON DELETE RESTRICT,
      human_token bigint NOT NULL DEFAULT 1 CHECK (human_token >= 1),
      deadline_at timestamptz,
      decision_outcome text,
      decision_reason text,
      actor_account_id uuid REFERENCES accounts(id) ON DELETE RESTRICT,
      entered_at timestamptz NOT NULL DEFAULT clock_timestamp(),
      completed_at timestamptz,
      UNIQUE (project_id, instance_id, step_generation),
      FOREIGN KEY (project_id, instance_id) REFERENCES sop_instances(project_id, id) ON DELETE RESTRICT
    );

    CREATE TABLE sop_instance_events (
      id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
      seq bigint GENERATED ALWAYS AS IDENTITY UNIQUE,
      project_id uuid NOT NULL,
      instance_id uuid NOT NULL,
      step_generation bigint NOT NULL CHECK (step_generation >= 1),
      from_status text,
      to_status text NOT NULL,
      event_type text NOT NULL CHECK (
        event_type IN (
          'created',
          'step_entered',
          'job_dispatched',
          'job_failed',
          'step_completed',
          'step_returned',
          'step_blocked',
          'step_escalated',
          'step_resumed',
          'step_retried',
          'cancelled',
          'paused',
          'reassigned',
          'supplement_submitted',
          'human_signed',
          'human_escalated'
        )
      ),
      step_id text NOT NULL,
      actor_account_id uuid REFERENCES accounts(id) ON DELETE RESTRICT,
      job_id uuid REFERENCES background_jobs(id) ON DELETE RESTRICT,
      key_digest text NOT NULL CHECK (key_digest ~ '^[a-f0-9]{64}$'),
      fingerprint text NOT NULL CHECK (fingerprint ~ '^[a-f0-9]{64}$'),
      dedupe_key text,
      request_id uuid NOT NULL,
      detail jsonb NOT NULL DEFAULT '{}'::jsonb CHECK (jsonb_typeof(detail) = 'object'),
      occurred_at timestamptz NOT NULL DEFAULT clock_timestamp(),
      FOREIGN KEY (project_id, instance_id) REFERENCES sop_instances(project_id, id) ON DELETE RESTRICT
    );
    CREATE UNIQUE INDEX uq_sop_instance_events_dedupe
      ON sop_instance_events (project_id, instance_id, dedupe_key) WHERE dedupe_key IS NOT NULL;
    CREATE INDEX ix_sop_instance_events_instance_seq
      ON sop_instance_events (instance_id, seq);
    CREATE TRIGGER immutable_sop_instance_events
      BEFORE UPDATE OR DELETE ON sop_instance_events
      FOR EACH ROW EXECUTE FUNCTION ct_observation_history_immutable();
    CREATE TRIGGER immutable_sop_instance_events_truncate
      BEFORE TRUNCATE ON sop_instance_events
      FOR EACH STATEMENT EXECUTE FUNCTION ct_observation_history_immutable();

    CREATE TABLE sop_instance_command_keys (
      id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
      project_id uuid NOT NULL,
      instance_id uuid NOT NULL,
      account_id uuid NOT NULL REFERENCES accounts(id) ON DELETE RESTRICT,
      actor_id uuid NOT NULL REFERENCES actor_subjects(id) ON DELETE RESTRICT,
      action text NOT NULL CHECK (action IN ('advance', 'resume', 'retry', 'escalate', 'cancel', 'human_sign', 'human_reassign', 'human_supplement', 'human_escalate')),
      key_digest text NOT NULL CHECK (key_digest ~ '^[a-f0-9]{64}$'),
      fingerprint text NOT NULL CHECK (fingerprint ~ '^[a-f0-9]{64}$'),
      event_id uuid NOT NULL REFERENCES sop_instance_events(id) ON DELETE RESTRICT,
      created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
      UNIQUE (project_id, account_id, actor_id, instance_id, action, key_digest),
      FOREIGN KEY (project_id, instance_id) REFERENCES sop_instances(project_id, id) ON DELETE RESTRICT
    );
    CREATE TRIGGER immutable_sop_instance_command_keys
      BEFORE UPDATE OR DELETE ON sop_instance_command_keys
      FOR EACH ROW EXECUTE FUNCTION ct_observation_history_immutable();
    CREATE TRIGGER immutable_sop_instance_command_keys_truncate
      BEFORE TRUNCATE ON sop_instance_command_keys
      FOR EACH STATEMENT EXECUTE FUNCTION ct_observation_history_immutable();
    """
        )
    )


def downgrade():
    op.get_bind().execute(
        text(
            """
    DO $$ BEGIN
      IF EXISTS (SELECT 1 FROM sop_instances) THEN
        RAISE EXCEPTION 'sop_instances_history_present' USING ERRCODE='23514';
      END IF;
    END $$;
    DROP TABLE
      sop_instance_command_keys,
      sop_instance_events,
      sop_instance_steps,
      sop_instances;
    DROP FUNCTION ct_sop_instance_pin_immutable();
    """
        )
    )
