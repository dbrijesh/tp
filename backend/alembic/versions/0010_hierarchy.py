"""enterprise hierarchy nodes, inherited settings and change plans (SPEC_BANK_ADMIN phase 27)

Revision ID: 0010
Revises: 0009
"""
from alembic import op

revision = "0010"
down_revision = "0009"
branch_labels = None
depends_on = None

TABLES = ("hierarchy_node", "hierarchy_setting", "hierarchy_change")


def upgrade() -> None:
    import app.models  # noqa: F401
    from app.core.db import Base

    bind = op.get_bind()
    for t in TABLES:
        Base.metadata.tables[t].create(bind, checkfirst=True)


def downgrade() -> None:
    for t in reversed(TABLES):
        op.execute(f"DROP TABLE IF EXISTS {t}")
