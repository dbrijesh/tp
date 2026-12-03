"""onboarding, KYB and client health tables (SPEC_BANK_ADMIN phase 27)

Revision ID: 0009
Revises: 0008
"""
from alembic import op

revision = "0009"
down_revision = "0008"
branch_labels = None
depends_on = None

TABLES = ("onboarding_case", "onboarding_stage_event", "kyb_check", "beneficial_owner", "sanctions_hit", "onboarding_document", "esign_envelope", "client_health", "nbp_suggestion")


def upgrade() -> None:
    import app.models  # noqa: F401
    from app.core.db import Base

    bind = op.get_bind()
    for t in TABLES:
        Base.metadata.tables[t].create(bind, checkfirst=True)


def downgrade() -> None:
    for t in reversed(TABLES):
        op.execute(f"DROP TABLE IF EXISTS {t}")
