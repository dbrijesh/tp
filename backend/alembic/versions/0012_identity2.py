"""authenticators, push, step-up, recovery, staff attributes, elevation, access flags (SPEC_BANK_ADMIN phase 28)

Revision ID: 0012
Revises: 0011
"""
from alembic import op

revision = "0012"
down_revision = "0011"
branch_labels = None
depends_on = None

TABLES = ("authenticator", "push_challenge", "step_up", "auth_decision", "recovery_attempt", "staff_attribute", "elevation_request", "access_flag", "identity_setting")


def upgrade() -> None:
    import app.models  # noqa: F401
    from app.core.db import Base

    bind = op.get_bind()
    for t in TABLES:
        Base.metadata.tables[t].create(bind, checkfirst=True)


def downgrade() -> None:
    for t in reversed(TABLES):
        op.execute(f"DROP TABLE IF EXISTS {t}")
