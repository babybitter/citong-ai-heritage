from alembic import op
from sqlalchemy import text

__doc__ = "Project-scoped administration permission and append-only setting history."
revision = "0036"
down_revision = "0035"
branch_labels = None
depends_on = None


def actions(prior, name, enable):
    conn = op.get_bind()
    definition = conn.scalar(
        text("""SELECT pg_get_constraintdef(oid) FROM pg_constraint
        WHERE conrelid='resource_authorizations'::regclass AND conname=:name"""),
        {"name": prior},
    )
    original = "'vision.configure'::text"
    expanded = original + ", 'project.admin'::text"
    old, new = (original, expanded) if enable else (expanded, original)
    if not definition or definition.count(old) != 1:
        raise ValueError("unexpected_project_admin_grant_actions")
    op.execute(f"ALTER TABLE resource_authorizations DROP CONSTRAINT {prior}")
    op.execute(
        f"ALTER TABLE resource_authorizations ADD CONSTRAINT {name} " + definition.replace(old, new)
    )


def upgrade():
    actions("ck_resource_authorization_actions_v34", "ck_resource_authorization_actions_v36", True)
    op.execute("""CREATE TABLE project_assistance_settings (
        project_id uuid NOT NULL REFERENCES projects(id), version bigint NOT NULL CHECK(version>0),
        previous text NOT NULL, selected text NOT NULL, reason text NOT NULL,
        actor_id uuid NOT NULL REFERENCES accounts(id), created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
        PRIMARY KEY(project_id,version),
        CHECK(previous IN ('inspection-reading-template-v1','inspection-measurement-template-v1')),
        CHECK(selected IN ('inspection-reading-template-v1','inspection-measurement-template-v1')))""")
    op.execute("""CREATE FUNCTION ct_immutable_assistance_setting() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN RAISE EXCEPTION 'project_configuration_history_immutable' USING ERRCODE='23514'; END $$""")
    op.execute("""CREATE TRIGGER project_assistance_history_append_only BEFORE UPDATE OR DELETE OR TRUNCATE
        ON project_assistance_settings FOR EACH STATEMENT EXECUTE FUNCTION ct_immutable_assistance_setting()""")


def downgrade():
    if op.get_bind().scalar(
        text("""SELECT EXISTS(SELECT FROM project_assistance_settings) OR
        EXISTS(SELECT FROM resource_authorizations WHERE 'project.admin'=ANY(allowed_actions))""")
    ):
        raise ValueError("project_administration_history_present")
    op.drop_table("project_assistance_settings")
    op.execute("DROP FUNCTION ct_immutable_assistance_setting()")
    actions("ck_resource_authorization_actions_v36", "ck_resource_authorization_actions_v34", False)
