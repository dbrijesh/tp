"""bank admin foundations: event store, search index, risk, policy core, config core, audit seals (SPEC_BANK_ADMIN phase 26)

Revision ID: 0008
Revises: 0007
"""
from alembic import op

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None

TABLES = ("biz_event", "event_delivery_retry", "risk_score", "policy", "policy_version", "policy_decision", "config_object", "config_version", "model_inventory", "audit_seal")


def upgrade() -> None:
    import app.models  # noqa: F401
    from app.core.db import Base

    bind = op.get_bind()
    for t in TABLES:
        Base.metadata.tables[t].create(bind, checkfirst=True)
    # SAM-127: one search index. Trigram tokenizer gives fuzzy matching on misspelt names. search_ref maps an entity to its row so updates do not scan the index.
    op.execute("""CREATE VIRTUAL TABLE IF NOT EXISTS search_doc USING fts5(entity_type UNINDEXED, entity_id UNINDEXED, company_id UNINDEXED, holding_company_id UNINDEXED,
                  title, body, keys, tokenize='trigram')""")
    op.execute("""CREATE TABLE IF NOT EXISTS search_ref (entity_type VARCHAR(24) NOT NULL, entity_id VARCHAR(40) NOT NULL, doc_rowid INTEGER NOT NULL, PRIMARY KEY (entity_type, entity_id))""")
    # SAM-329..331: the audit chain and its seals cannot be changed or removed, not even by SQL typed into a console.
    op.execute("""CREATE TRIGGER IF NOT EXISTS audit_event_no_update BEFORE UPDATE ON audit_event BEGIN SELECT RAISE(ABORT, 'audit_event is append-only'); END""")
    op.execute("""CREATE TRIGGER IF NOT EXISTS audit_event_no_delete BEFORE DELETE ON audit_event BEGIN SELECT RAISE(ABORT, 'audit_event is append-only'); END""")
    op.execute("""CREATE TRIGGER IF NOT EXISTS audit_seal_no_update BEFORE UPDATE ON audit_seal BEGIN SELECT RAISE(ABORT, 'audit_seal is append-only'); END""")
    op.execute("""CREATE TRIGGER IF NOT EXISTS audit_seal_no_delete BEFORE DELETE ON audit_seal BEGIN SELECT RAISE(ABORT, 'audit_seal is append-only'); END""")
    op.execute("""CREATE TRIGGER IF NOT EXISTS biz_event_no_update BEFORE UPDATE ON biz_event BEGIN SELECT RAISE(ABORT, 'biz_event is append-only'); END""")


def downgrade() -> None:
    for t in ("audit_event_no_update", "audit_event_no_delete", "audit_seal_no_update", "audit_seal_no_delete", "biz_event_no_update"):
        op.execute(f"DROP TRIGGER IF EXISTS {t}")
    op.execute("DROP TABLE IF EXISTS search_ref")
    op.execute("DROP TABLE IF EXISTS search_doc")
    for t in reversed(TABLES):
        op.execute(f"DROP TABLE IF EXISTS {t}")
