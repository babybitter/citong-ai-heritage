from pathlib import Path

from alembic import op
from sqlalchemy import text

__doc__ = "Immutable reviews, expert decisions and real inspection dispatch receipts."
revision = "0016"
down_revision = "0015"
branch_labels = None
depends_on = None


def execute(source):
    connection = op.get_bind()
    schema = op.get_context().config.attributes["schema"]
    quoted = connection.dialect.identifier_preparer.quote_schema(schema)
    connection.execute(
        text(
            source.replace(
                "SET search_path FROM CURRENT", f"SET search_path = pg_catalog, {quoted}, pg_temp"
            )
        )
    )


def upgrade():
    execute(Path(__file__).with_suffix(".sql").read_text(encoding="utf-8"))


def downgrade():
    execute("""
    DO $$ BEGIN
    IF EXISTS(SELECT 1 FROM expert_review_key_identity)
     OR EXISTS(SELECT 1 FROM expert_reviews)
     OR EXISTS(SELECT 1 FROM expert_review_versions)
     OR EXISTS(SELECT 1 FROM expert_review_decisions)
     OR EXISTS(SELECT 1 FROM expert_review_operations)
     OR EXISTS(SELECT 1 FROM expert_review_replays)
     OR EXISTS(SELECT 1 FROM review_dispatch_receipts)
     OR EXISTS(SELECT 1 FROM resource_authorizations WHERE allowed_actions && ARRAY['review.assign','review.read','review.dispute'])
    THEN RAISE EXCEPTION 'expert_reviews_downgrade_requires_empty_history' USING ERRCODE='23514'; END IF;
    END $$;
    """)
    original = Path(__file__).with_name("0014_observation_commands.sql").read_text(encoding="utf-8")
    for name in ("ct_inspection_revision_guard", "ct_inspection_supplement_receipt_guard"):
        function_start = original.index("FUNCTION " + name + "(")
        start = original.rfind("CREATE", 0, function_start)
        end = original.index("END $$;", start) + len("END $$;")
        execute(original[start:end].replace("CREATE FUNCTION", "CREATE OR REPLACE FUNCTION", 1))
    execute("""
    DROP FUNCTION ct_expert_review_version_guard() CASCADE;
    DROP FUNCTION ct_review_dispatch_guard() CASCADE;
    DROP FUNCTION ct_expert_review_decision_guard() CASCADE;
    DROP FUNCTION ct_expert_review_operation_guard() CASCADE;
    DROP FUNCTION ct_expert_review_evidence_matches(expert_review_versions,expert_reviews);
    ALTER TABLE expert_reviews DROP CONSTRAINT fk_expert_review_head;
    ALTER TABLE expert_reviews DROP CONSTRAINT fk_expert_review_predecessor;
    ALTER TABLE expert_reviews DROP CONSTRAINT fk_expert_review_predecessor_decision;
    ALTER TABLE expert_review_versions DROP CONSTRAINT fk_expert_review_version_decision;
    ALTER TABLE expert_review_versions DROP CONSTRAINT fk_expert_review_version_operation;
    ALTER TABLE expert_review_versions DROP CONSTRAINT fk_expert_review_version_dispatch;
    ALTER TABLE expert_review_decisions DROP CONSTRAINT fk_expert_review_decision_operation;
    DROP TABLE review_dispatch_receipts;
    DROP TABLE expert_review_replays;
    DROP TABLE expert_review_operations;
    DROP TABLE expert_review_decisions;
    DROP TABLE expert_review_versions;
    DROP TABLE expert_reviews;
    DROP TABLE expert_review_key_identity;
    """)
    prior = Path(__file__).with_name("0015_condition_commands.sql").read_text(encoding="utf-8")
    execute(
        prior[
            prior.index("DO $$ DECLARE old_name text; BEGIN") : prior.index(
                "CREATE TABLE condition_command_key_identity"
            )
        ]
    )
