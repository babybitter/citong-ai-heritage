from pathlib import Path

from alembic import op
from sqlalchemy import text

__doc__ = (
    "Track immutable observations, candidates and condition relationship history.\n"
    "\n"
    "Upgrade is additive and seeds no real evidence, label or professional decision.\n"
    "Back up populated targets before the migration. Downgrade destroys this module's history;\n"
    "prefer forward repair, and require backup evidence outside owned tests."
)
revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None


def upgrade():
    connection = op.get_bind()
    schema = op.get_context().config.attributes["schema"]
    quoted = connection.dialect.identifier_preparer.quote_schema(schema)
    source = Path(__file__).with_suffix(".sql").read_text(encoding="utf-8")
    source = source.replace(
        "SET search_path FROM CURRENT", f"SET search_path = pg_catalog, {quoted}, pg_temp"
    )
    connection.execute(text(source))


def downgrade():
    for table, name in (
        ("candidate_condition_links", "fk_condition_link_current"),
        ("conditions", "fk_condition_current"),
        ("observations", "fk_observation_current"),
    ):
        op.drop_constraint(name, table, type_="foreignkey")
    for table in (
        "condition_lineage_participants",
        "candidate_condition_link_versions",
        "candidate_condition_links",
        "condition_versions",
        "conditions",
        "condition_change_events",
        "observation_candidates",
        "observation_versions",
        "observations",
    ):
        op.drop_table(table)
    for name in (
        "ct_condition_event_complete",
        "ct_observation_version_published",
        "ct_condition_event_same_transaction",
        "ct_observation_identity_guard",
        "ct_observation_history_immutable",
    ):
        op.execute(f"DROP FUNCTION {name}()")
