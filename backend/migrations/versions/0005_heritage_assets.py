"""Add project-scoped heritage assets and immutable observation-point revisions.

Upgrade: additive. No real location, approval, photograph or professional fact is
seeded. Back up populated targets before migration under T029's procedure.
Downgrade: destroys asset identity/history; restore or forward-fix is preferred.
An existing backup reference is required outside owned disposable test schemas.
"""

from pathlib import Path

from alembic import op
from sqlalchemy import text

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None


def upgrade():
    # SQLAlchemy compiles literal % in PostgreSQL format() for the DBAPI.
    op.get_bind().execute(text(Path(__file__).with_suffix(".sql").read_text(encoding="utf-8")))


def downgrade():
    op.execute("DROP VIEW current_heritage_assets")
    op.drop_constraint("fk_asset_current_version", "heritage_assets", type_="foreignkey")
    for table in ("heritage_asset_versions", "heritage_assets", "heritage_places"):
        op.drop_table(table)
    for function in (
        "ct_asset_identity_and_version",
        "ct_asset_version_published",
        "ct_keep_asset_history",
    ):
        op.execute(f"DROP FUNCTION {function}()")
