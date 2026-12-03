"""change risk, evidence and copilot plans (SPEC_BANK_ADMIN phase 34)

Revision ID: 0020
Revises: 0019
"""
from alembic import op

revision = "0020"
down_revision = "0019"
branch_labels = None
depends_on = None

TABLES = ("change_risk", "callback_task", "fraud_signal", "audit_engagement", "evidence_pack", "control_test_result", "control_exception", "copilot_plan")


def upgrade() -> None:
    import app.models  # noqa: F401
    from app.core.db import Base

    bind = op.get_bind()
    for t in TABLES:
        Base.metadata.tables[t].create(bind, checkfirst=True)


def downgrade() -> None:
    for t in reversed(TABLES):
        op.execute(f"DROP TABLE IF EXISTS {t}")
