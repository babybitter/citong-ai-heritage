from alembic import op
from sqlalchemy import text

__doc__ = "Store the provenance of an extractive assistance run within its project."
revision = "0033"
down_revision = "0032"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        CREATE TABLE knowledge_assistance_runs (
            id uuid PRIMARY KEY,
            project_id uuid NOT NULL REFERENCES projects(id),
            account_id uuid NOT NULL REFERENCES accounts(id),
            key_hash char(64) NOT NULL,
            input_hash char(64) NOT NULL,
            evidence_hash char(64) NOT NULL,
            source_refs jsonb NOT NULL,
            generator text NOT NULL,
            prompt_version text NOT NULL,
            rule_version text NOT NULL,
            index_version text NOT NULL,
            disposition text NOT NULL,
            created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
            UNIQUE (project_id, account_id, key_hash)
        )
    """)


def downgrade():
    if op.get_bind().scalar(text("SELECT EXISTS (SELECT 1 FROM knowledge_assistance_runs)")):
        raise ValueError("knowledge_assistance_history_present")
    op.drop_table("knowledge_assistance_runs")
