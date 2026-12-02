"""T036 scoped authorization inputs; 0006 belongs to T032 and is not rewritten."""

from pathlib import Path

from alembic import op

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None


def upgrade():
    op.get_bind().exec_driver_sql(Path(__file__).with_suffix(".sql").read_text(encoding="utf-8"))


def downgrade():
    connection = op.get_bind()
    for name in (
        "authorization_events",
        "service_credentials",
        "resource_authorizations",
        "project_appointments",
        "professional_qualifications",
    ):
        op.drop_table(name)
    connection.exec_driver_sql("DROP FUNCTION ct_authorization_input_revoke_only()")
    connection.exec_driver_sql("DROP FUNCTION ct_authorization_event_immutable()")
    connection.exec_driver_sql(
        "ALTER TABLE membership_authorization_versions DROP CONSTRAINT ck_membership_explicit_actions"
    )
    # Deliberately fails if new history uses sop.publish. Never erase accepted grants
    # to make a destructive downgrade pass; use the T029 backup/restore procedure.
    connection.exec_driver_sql(
        "ALTER TABLE membership_authorization_versions ADD CONSTRAINT ck_membership_explicit_actions CHECK (ct_unique_known_values(explicit_actions, ARRAY['capture.execute','evidence.download','evidence.export','asset.maintain','sop.draft','knowledge.publish','report.draft','report.publish'],true))"
    )
