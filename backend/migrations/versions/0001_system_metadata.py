import sqlalchemy as sa
from alembic import op

__doc__ = (
    "Create platform metadata, not heritage business tables.\n"
    "\n"
    "Upgrade: additive, no existing rows changed. Backup required for populated targets.\n"
    "Downgrade: drops metadata; snapshot/export and approved restoration plan required."
)
revision = "0001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "system_metadata",
        sa.Column("key", sa.Text(), primary_key=True),
        sa.Column("value", sa.Text(), nullable=False),
        sa.CheckConstraint("length(trim(key)) > 0", name="ck_system_metadata_key_nonempty"),
    )


def downgrade():
    op.drop_table("system_metadata")
