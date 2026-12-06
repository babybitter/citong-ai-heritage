from pathlib import Path

from alembic import op

__doc__ = (
    "Add project-scoped identity and immutable authorization versions.\n"
    "\n"
    "Upgrade is additive. Downgrade removes identity/permission history and is therefore\n"
    "only safe in disposable tests or through the migration backup/restore procedure.\n"
    "No real accounts, appointments, or global business administrator are seeded."
)
revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade():
    connection = op.get_bind()
    schema = op.get_context().config.attributes["schema"]
    quoted_schema = connection.dialect.identifier_preparer.quote_schema(schema)
    source = Path(__file__).with_suffix(".sql").read_text(encoding="utf-8")
    source = source.replace(
        "SET search_path FROM CURRENT",
        f"SET search_path = pg_catalog, {quoted_schema}, pg_temp",
    )
    connection.exec_driver_sql(source)


def downgrade():
    connection = op.get_bind()
    connection.exec_driver_sql("DROP VIEW active_project_role_bindings")
    connection.exec_driver_sql(
        "ALTER TABLE project_memberships DROP CONSTRAINT fk_member_current_authorization"
    )
    for name in (
        "platform_role_grants",
        "membership_authorization_versions",
        "project_memberships",
        "projects",
        "organization_memberships",
        "accounts",
        "actor_subjects",
        "organizations",
    ):
        op.drop_table(name)
    for signature in (
        "ct_unique_known_values(text[],text[],boolean)",
        "ct_keep_authorization_history()",
        "ct_advance_membership_version()",
        "ct_authorization_version_is_published()",
        "ct_guard_account_identity()",
        "ct_guard_project_identity()",
        "ct_guard_subject_identity()",
        "ct_revoke_platform_grant_only()",
    ):
        connection.exec_driver_sql("DROP FUNCTION " + signature)
