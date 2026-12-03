"""fraud locks (SPEC_BANK_ADMIN phase 31, ENT-41)

Revision ID: 0017
Revises: 0016
"""
from alembic import op

revision = "0017"
down_revision = "0016"
branch_labels = None
depends_on = None


def upgrade() -> None:
    import app.models  # noqa: F401
    from app.core.db import Base

    Base.metadata.tables["fraud_lock"].create(op.get_bind(), checkfirst=True)


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS fraud_lock")
