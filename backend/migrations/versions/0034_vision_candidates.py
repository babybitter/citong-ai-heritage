from alembic import op
from sqlalchemy import text

__doc__ = "Project model selection history and immutable job-bound candidate evidence."
revision = "0034"
down_revision = "0033"
branch_labels = None
depends_on = None


def grant_actions(previous, following, enable):
    conn = op.get_bind()
    constraint = conn.scalar(
        text("""SELECT pg_get_constraintdef(oid) FROM pg_constraint
        WHERE conrelid='resource_authorizations'::regclass AND conname=:name"""),
        {"name": previous},
    )
    original = "'analysis.request'::text"
    expanded = original + ", 'vision.configure'::text"
    source, target = (original, expanded) if enable else (expanded, original)
    if not constraint or constraint.count(source) != 1:
        raise ValueError("unexpected_grant_action_constraint")
    op.execute(f"ALTER TABLE resource_authorizations DROP CONSTRAINT {previous}")
    op.execute(
        f"ALTER TABLE resource_authorizations ADD CONSTRAINT {following} "
        + constraint.replace(source, target)
    )


def upgrade():
    grant_actions(
        "ck_resource_authorization_actions_v23", "ck_resource_authorization_actions_v34", True
    )
    op.execute("""CREATE TABLE vision_model_selections (
        project_id uuid NOT NULL REFERENCES projects(id), version bigint NOT NULL CHECK(version>0),
        selected text NOT NULL, prior text NOT NULL, reason text NOT NULL, actor_id uuid NOT NULL REFERENCES accounts(id),
        key_hash char(64) NOT NULL, input_hash char(64) NOT NULL, created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
        PRIMARY KEY(project_id,version), UNIQUE(project_id,actor_id,key_hash))""")
    op.execute("""CREATE TABLE vision_candidates (
        job_id uuid PRIMARY KEY REFERENCES background_jobs(id), project_id uuid NOT NULL REFERENCES projects(id),
        capture_id uuid NOT NULL, evidence_file_id uuid NOT NULL, selection_version bigint NOT NULL,
        result jsonb NOT NULL, created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
        FOREIGN KEY(project_id,capture_id) REFERENCES evidence_captures(project_id,id),
        FOREIGN KEY(project_id,evidence_file_id) REFERENCES evidence_files(project_id,id),
        FOREIGN KEY(project_id,selection_version) REFERENCES vision_model_selections(project_id,version))""")
    op.execute(
        "CREATE INDEX vision_candidates_by_capture ON vision_candidates(project_id,capture_id,created_at)"
    )


def downgrade():
    conn = op.get_bind()
    if conn.scalar(
        text("""SELECT EXISTS(SELECT 1 FROM vision_model_selections)
        OR EXISTS(SELECT 1 FROM resource_authorizations WHERE 'vision.configure'=ANY(allowed_actions))""")
    ):
        raise ValueError("vision_selection_history_present")
    op.drop_table("vision_candidates")
    op.drop_table("vision_model_selections")
    grant_actions(
        "ck_resource_authorization_actions_v34", "ck_resource_authorization_actions_v23", False
    )
