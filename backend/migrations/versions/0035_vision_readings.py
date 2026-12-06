from alembic import op
from sqlalchemy import text

__doc__ = "Bind multimodal readings to exact visual and knowledge runs."
revision = "0035"
down_revision = "0034"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""CREATE TABLE vision_readings (
        job_id uuid PRIMARY KEY REFERENCES vision_candidates(job_id),
        knowledge_run uuid REFERENCES knowledge_assistance_runs(id),
        workflow_version text NOT NULL,
        stages jsonb NOT NULL CHECK(jsonb_typeof(stages)='array'),
        summary jsonb NOT NULL CHECK(jsonb_typeof(summary)='object')
    )""")


def downgrade():
    if op.get_bind().scalar(text("SELECT EXISTS(SELECT 1 FROM vision_readings)")):
        raise ValueError("vision_reading_history_present")
    op.drop_table("vision_readings")
