"""access review exports, support questions, copilot recommendations (SPEC_BANK_ADMIN phase 29)

Revision ID: 0013
Revises: 0012
"""
from alembic import op

revision = "0013"
down_revision = "0012"
branch_labels = None
depends_on = None

TABLES = ("access_review_export", "support_question", "copilot_recommendation")


def upgrade() -> None:
    import app.models  # noqa: F401
    from app.core.db import Base

    bind = op.get_bind()
    for t in TABLES:
        Base.metadata.tables[t].create(bind, checkfirst=True)


def downgrade() -> None:
    for t in reversed(TABLES):
        op.execute(f"DROP TABLE IF EXISTS {t}")
