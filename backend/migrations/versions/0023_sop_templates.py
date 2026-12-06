from pathlib import Path

from alembic import op
from sqlalchemy import text

__doc__ = "Versioned SOP definitions, approvals, immutable history and instance pins."
revision = "0023"
down_revision = "0022"
branch_labels = None
depends_on = None


def actions(conn, prior, new, enable):
    previous = conn.execute(
        text(
            "SELECT pg_get_constraintdef(oid) FROM pg_constraint WHERE conrelid='resource_authorizations'::regclass AND conname=:name"
        ),
        {"name": prior},
    ).scalar_one()
    old = "'sop.draft'::text"
    expanded = "'sop.template.read'::text, 'sop.disable'::text, " + old
    source, target = (old, expanded) if enable else (expanded, old)
    if previous.count(source) != 1:
        raise RuntimeError("Unexpected SOP action inventory")
    conn.execute(text(f"ALTER TABLE resource_authorizations DROP CONSTRAINT {prior}"))
    conn.execute(
        text(
            f"ALTER TABLE resource_authorizations ADD CONSTRAINT {new} "
            + previous.replace(source, target)
        )
    )


def upgrade():
    conn = op.get_bind()
    actions(
        conn, "ck_resource_authorization_actions_v17", "ck_resource_authorization_actions_v23", True
    )
    schema = conn.dialect.identifier_preparer.quote_schema(
        op.get_context().config.attributes["schema"]
    )
    conn.execute(
        text(
            Path(__file__)
            .with_suffix(".sql")
            .read_text(encoding="utf8")
            .replace(
                "SET search_path FROM CURRENT", f"SET search_path = pg_catalog, {schema}, pg_temp"
            )
        )
    )


def downgrade():
    conn = op.get_bind()
    conn.execute(
        text("""
    DO $$ BEGIN IF EXISTS(SELECT 1 FROM sop_templates) OR EXISTS(SELECT 1 FROM resource_authorizations WHERE allowed_actions && ARRAY['sop.template.read','sop.disable']) THEN RAISE EXCEPTION 'sop_downgrade_requires_empty_history' USING ERRCODE='23514'; END IF; END $$;
    ALTER TABLE sop_templates DROP CONSTRAINT sop_head_event;
    DROP TABLE sop_instance_bindings,sop_template_events,sop_template_definitions,sop_templates;
    DROP FUNCTION ct_sop_head();
    DROP FUNCTION ct_sop_event();
    DROP FUNCTION ct_sop_binding();
    """)
    )
    actions(
        conn,
        "ck_resource_authorization_actions_v23",
        "ck_resource_authorization_actions_v17",
        False,
    )
