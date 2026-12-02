"""Use the caller's transaction, lock, and isolated schema."""

from alembic import context

from citong.infrastructure.database import Base

config = context.config
connection = config.attributes.get("connection")
if connection is None:
    raise RuntimeError("Use python -m citong.migrations with an explicit env file")
context.configure(
    connection=connection,
    target_metadata=Base.metadata,
    version_table_schema=config.attributes["schema"],
    compare_type=True,
)
with context.begin_transaction():
    context.run_migrations()
