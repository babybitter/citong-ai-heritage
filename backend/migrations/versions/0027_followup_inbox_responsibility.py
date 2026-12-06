from alembic import op
from sqlalchemy import text

__doc__ = "Route follow-up work to the person who can act on its current stage."
revision = "0027"
down_revision = "0026"
branch_labels = None
depends_on = None


def upgrade():
    op.get_bind().execute(
        text("""
        CREATE VIEW current_followup_responsibility AS
        SELECT t.project_id, t.id,
            CASE WHEN v.state='awaiting_acceptance' THEN v.expert_account_id
                 WHEN v.state IN ('feedback_submitted','professionally_checked') THEN t.manager_account_id
                 ELSE v.assignee_account_id END AS account_id
        FROM followup_tasks t JOIN followup_task_versions v
          ON (v.project_id,v.followup_id,v.version)=(t.project_id,t.id,t.current_version);

        ALTER VIEW personal_work_items RENAME TO personal_work_items_0020;
        CREATE VIEW personal_work_items AS
        SELECT w.project_id,COALESCE(f.account_id,w.recipient) AS recipient,w.resource_kind,
               w.resource_id,w.state,w.title,w.due_at
        FROM personal_work_items_0020 w LEFT JOIN current_followup_responsibility f
          ON w.resource_kind='followup' AND (f.project_id,f.id)=(w.project_id,w.resource_id);

        ALTER VIEW personal_notice_sources RENAME TO personal_notice_sources_0020;
        CREATE VIEW personal_notice_sources AS
        SELECT n.project_id,COALESCE(f.account_id,n.recipient) AS recipient,n.resource_kind,
               n.resource_id,n.event_kind,n.event_key,n.occurred_at
        FROM personal_notice_sources_0020 n LEFT JOIN current_followup_responsibility f
          ON n.resource_kind='followup' AND n.event_kind='overdue'
          AND (f.project_id,f.id)=(n.project_id,n.resource_id);
    """)
    )


def downgrade():
    op.get_bind().execute(
        text("""
        DROP VIEW personal_work_items, personal_notice_sources, current_followup_responsibility;
        ALTER VIEW personal_work_items_0020 RENAME TO personal_work_items;
        ALTER VIEW personal_notice_sources_0020 RENAME TO personal_notice_sources;
    """)
    )
