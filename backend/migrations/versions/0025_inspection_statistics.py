from alembic import op
from sqlalchemy import text

__doc__ = "Immutable coverage statements on exact signed inspection submissions."
revision = "0025"
down_revision = "0024"
branch_labels = None
depends_on = None


def upgrade():
    op.get_bind().execute(
        text("""
        CREATE TABLE inspection_coverage_statements (
          project_id uuid NOT NULL, decision_id uuid NOT NULL, execution_id uuid NOT NULL,
          submission_version bigint NOT NULL, point_id uuid NOT NULL,
          coverage text NOT NULL CHECK (coverage IN ('covered','limited')),
          basis text NOT NULL CHECK (length(btrim(basis)) BETWEEN 1 AND 2000),
          PRIMARY KEY(project_id,decision_id,point_id),
          FOREIGN KEY(project_id,decision_id) REFERENCES expert_review_decisions(project_id,id),
          FOREIGN KEY(project_id,execution_id,submission_version,point_id)
            REFERENCES inspection_submission_items(project_id,execution_id,execution_version,point_id)
        );
        CREATE INDEX coverage_by_submission ON inspection_coverage_statements
          (project_id,execution_id,submission_version,point_id);
        CREATE TRIGGER immutable_coverage BEFORE UPDATE OR DELETE ON inspection_coverage_statements
          FOR EACH ROW EXECUTE FUNCTION ct_observation_history_immutable();
        CREATE TRIGGER retain_coverage BEFORE TRUNCATE ON inspection_coverage_statements
          FOR EACH STATEMENT EXECUTE FUNCTION ct_keep_asset_history();
    """)
    )


def downgrade():
    op.get_bind().execute(
        text("""
        DO $$ BEGIN IF EXISTS(SELECT FROM inspection_coverage_statements) THEN
          RAISE EXCEPTION 'inspection_coverage_history_present' USING ERRCODE='23514';
        END IF; END $$;
        DROP TABLE inspection_coverage_statements;
    """)
    )
