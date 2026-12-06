from pathlib import Path

from alembic import op
from sqlalchemy import text

__doc__ = "Versioned follow-up tasks with stable assignments and separate professional closure."
revision = "0017"
down_revision = "0016"
branch_labels = None
depends_on = None


def action_constraint():
    source = Path(__file__).with_name("0016_expert_reviews.sql").read_text(encoding="utf-8")
    return source[
        source.index("ALTER TABLE resource_authorizations ADD") : source.index(
            "CREATE TABLE expert_review_key_identity"
        )
    ]


def upgrade():
    connection = op.get_bind()
    connection.execute(
        text(
            "ALTER TABLE resource_authorizations DROP CONSTRAINT ck_resource_authorization_actions_v16"
        )
    )
    connection.execute(
        text(
            action_constraint()
            .replace("_v16", "_v17")
            .replace(
                "ARRAY['review.assign'",
                "ARRAY['followup.manage','followup.close.checked','review.assign'",
            )
        )
    )
    schema = op.get_context().config.attributes["schema"]
    quoted = connection.dialect.identifier_preparer.quote_schema(schema)
    sql = Path(__file__).with_suffix(".sql").read_text(encoding="utf-8")
    connection.execute(
        text(
            sql.replace(
                "SET search_path FROM CURRENT", f"SET search_path = pg_catalog, {quoted}, pg_temp"
            )
        )
    )


def downgrade():
    connection = op.get_bind()
    connection.execute(
        text("""
      DO $$ BEGIN
      IF EXISTS(SELECT 1 FROM followup_tasks) OR EXISTS(SELECT 1 FROM resource_authorizations WHERE allowed_actions && ARRAY['followup.manage','followup.close.checked'])
      THEN RAISE EXCEPTION 'followup_history_present' USING ERRCODE='23514'; END IF;
      END $$;
      ALTER TABLE followup_task_versions DROP CONSTRAINT fk_followup_operation;
      DROP FUNCTION ct_followup_transition_guard() CASCADE;
      DROP TABLE followup_operations, followup_key_identity;
      ALTER TABLE followup_tasks DROP CONSTRAINT fk_followup_head;
      DROP TABLE followup_task_versions, followup_tasks;
      DROP FUNCTION ct_followup_head_guard();
      ALTER TABLE resource_authorizations DROP CONSTRAINT ck_resource_authorization_actions_v17;
    """)
    )
    connection.execute(text(action_constraint()))
