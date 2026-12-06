import sqlalchemy as sa
from alembic import op

__doc__ = (
    "Add change timestamp without replacing existing metadata.\n"
    "\n"
    "Upgrade: additive, backfills transaction time for old rows (not their unknown past).\n"
    "Downgrade: loses this timestamp; backup/restore required outside disposable tests."
)
revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "system_metadata",
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
    )


def downgrade():
    op.drop_column("system_metadata", "updated_at")
