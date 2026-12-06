from pathlib import Path

from alembic import op
from sqlalchemy import text

__doc__ = (
    "Add server-side credentials, revocable sessions and shared login budgets.\n"
    "\n"
    "No account or password is seeded. Downgrade deletes authentication history and is\n"
    "only appropriate for owned test schemas or explicit recovery procedure."
)
revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade():
    source = Path(__file__).with_suffix(".sql").read_text(encoding="utf-8")
    op.get_bind().execute(text(source))


def downgrade():
    for table in (
        "auth_security_events",
        "auth_rate_buckets",
        "auth_sessions",
        "account_credentials",
    ):
        op.drop_table(table)
