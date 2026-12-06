from alembic import op
from sqlalchemy import text

__doc__ = (
    "SOP human-step decisions ledger, concurrency unique final-sign index, and action constraint."
)
revision = "0031"
down_revision = "0030"
branch_labels = None
depends_on = None


def upgrade():
    op.get_bind().execute(
        text(
            """
    ALTER TABLE sop_instance_command_keys DROP CONSTRAINT IF EXISTS sop_instance_command_keys_action_check;
    ALTER TABLE sop_instance_command_keys ADD CONSTRAINT sop_instance_command_keys_action_check
      CHECK (
        action IN (
          'advance',
          'resume',
          'retry',
          'escalate',
          'cancel',
          'human_sign',
          'human_reassign',
          'human_supplement',
          'human_escalate',
          'human_pause'
        )
      );

    CREATE TABLE sop_human_decisions (
      id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
      project_id uuid NOT NULL,
      instance_id uuid NOT NULL,
      step_generation bigint NOT NULL CHECK (step_generation >= 1),
      step_id text NOT NULL CHECK (length(trim(step_id)) > 0),
      human_token bigint NOT NULL CHECK (human_token >= 1),
      action text NOT NULL CHECK (
        action IN ('human_sign', 'human_reassign', 'human_supplement', 'human_escalate', 'human_pause')
      ),
      decision_outcome text CHECK (
        decision_outcome IS NULL OR decision_outcome IN (
          'confirmed',
          'supplement',
          'escalate',
          'overdue_escalated',
          'paused',
          'reassigned',
          'supplemented'
        )
      ),
      opinion text NOT NULL CHECK (length(trim(opinion)) BETWEEN 1 AND 2000),
      reason text NOT NULL CHECK (length(trim(reason)) BETWEEN 1 AND 2000),
      evidence_refs jsonb NOT NULL DEFAULT '[]'::jsonb CHECK (jsonb_typeof(evidence_refs) = 'array'),
      assignee_account_id uuid REFERENCES accounts(id) ON DELETE RESTRICT,
      actor_account_id uuid NOT NULL REFERENCES accounts(id) ON DELETE RESTRICT,
      actor_subject_id uuid NOT NULL REFERENCES actor_subjects(id) ON DELETE RESTRICT,
      authorization_input_ids uuid[] NOT NULL DEFAULT ARRAY[]::uuid[],
      authoritative_event_id uuid NOT NULL REFERENCES sop_instance_events(id) ON DELETE RESTRICT,
      occurred_at timestamptz NOT NULL DEFAULT clock_timestamp(),
      FOREIGN KEY (project_id, instance_id) REFERENCES sop_instances(project_id, id) ON DELETE RESTRICT,
      FOREIGN KEY (project_id, instance_id, step_generation)
        REFERENCES sop_instance_steps(project_id, instance_id, step_generation) ON DELETE RESTRICT
    );
    CREATE UNIQUE INDEX uq_sop_human_single_final_sign
      ON sop_human_decisions (project_id, instance_id, step_generation, human_token)
      WHERE action = 'human_sign';
    CREATE INDEX ix_sop_human_decisions_instance
      ON sop_human_decisions (project_id, instance_id, occurred_at ASC, id ASC);
    CREATE TRIGGER immutable_sop_human_decisions
      BEFORE UPDATE OR DELETE ON sop_human_decisions
      FOR EACH ROW EXECUTE FUNCTION ct_observation_history_immutable();
    CREATE TRIGGER immutable_sop_human_decisions_truncate
      BEFORE TRUNCATE ON sop_human_decisions
      FOR EACH STATEMENT EXECUTE FUNCTION ct_observation_history_immutable();
    """
        )
    )


def downgrade():
    op.get_bind().execute(
        text(
            """
    DO $$ BEGIN
      IF EXISTS (SELECT 1 FROM sop_human_decisions) THEN
        RAISE EXCEPTION 'sop_human_decisions_history_present' USING ERRCODE='23514';
      END IF;
    END $$;
    DROP TABLE sop_human_decisions;
    ALTER TABLE sop_instance_command_keys DROP CONSTRAINT IF EXISTS sop_instance_command_keys_action_check;
    ALTER TABLE sop_instance_command_keys ADD CONSTRAINT sop_instance_command_keys_action_check
      CHECK (
        action IN (
          'advance',
          'resume',
          'retry',
          'escalate',
          'cancel',
          'human_sign',
          'human_reassign',
          'human_supplement',
          'human_escalate'
        )
      );
    """
        )
    )
