"""Create platform metadata, not heritage business tables.

Upgrade: additive, no existing rows changed. Backup required for populated targets.
Downgrade: drops metadata; snapshot/export and approved restoration plan required.
"""

import sqlalchemy as sa
from alembic import op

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
