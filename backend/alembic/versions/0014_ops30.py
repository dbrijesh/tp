"""cut-off extensions, flow events, AIOps alerts, incidents, runbook runs, simulated faults (SPEC_BANK_ADMIN phase 30)

Revision ID: 0014
Revises: 0013
"""
from alembic import op

revision = "0014"
down_revision = "0013"
branch_labels = None
depends_on = None

TABLES = ("cutoff_extension", "flow_event", "aiops_alert", "ops_incident", "runbook_run", "sim_fault", "calendar_change_log")


def upgrade() -> None:
    import app.models  # noqa: F401
    from app.core.db import Base

    bind = op.get_bind()
    for t in TABLES:
        Base.metadata.tables[t].create(bind, checkfirst=True)


def downgrade() -> None:
    for t in reversed(TABLES):
        op.execute(f"DROP TABLE IF EXISTS {t}")
