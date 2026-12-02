"""T040 durable upload intents, exact object registry and download grants.

Adjacent migration from accepted T039 0010; this revision has its own review gate.
No service credentials, keys, permissions or evidence are seeded here.
"""

from pathlib import Path

from alembic import op
from sqlalchemy import text

revision = "0011"
down_revision = "0010"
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
    op.get_bind().execute(
        text("""
        DO $$ BEGIN
        IF EXISTS(SELECT 1 FROM storage_key_epochs)
          OR EXISTS(SELECT 1 FROM upload_intents)
          OR EXISTS(SELECT 1 FROM storage_objects)
          OR EXISTS(SELECT 1 FROM upload_operations)
          OR EXISTS(SELECT 1 FROM evidence_download_grants)
        THEN RAISE EXCEPTION 'storage_downgrade_requires_empty_history' USING ERRCODE='23514'; END IF;
        END $$;
    """)
    )
    for name in (
        "evidence_download_grants",
        "upload_operations",
        "storage_objects",
        "upload_intents",
        "storage_key_epochs",
    ):
        op.drop_table(name)
    for name in (
        "ct_download_grant_guard",
        "ct_upload_operation_guard",
        "ct_storage_object_guard",
        "ct_upload_intent_guard",
        "ct_storage_key_guard",
        "ct_storage_no_truncate",
    ):
        op.get_bind().execute(text(f"DROP FUNCTION {name}()"))
