"""FTS5 virtual tables (transactions, payees, help articles) kept in sync by triggers (SPEC 4.2, 4.4).

Revision ID: 0002
Revises: 0001
"""
from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Transactions: external-content table over the base table's rowid. Triggers are (re)created by the seed after bulk load.
    op.execute("""CREATE VIRTUAL TABLE txn_fts USING fts5(description, counterparty_name, addenda_text, remittance_text,
                  content='transaction', content_rowid='rowid', tokenize='porter unicode61')""")
    for stmt in (
        """CREATE TRIGGER txn_ai AFTER INSERT ON "transaction" BEGIN
             INSERT INTO txn_fts(rowid, description, counterparty_name, addenda_text, remittance_text)
             VALUES (new.rowid, new.description, new.counterparty_name, new.addenda_text, new.remittance_text); END""",
        """CREATE TRIGGER txn_ad AFTER DELETE ON "transaction" BEGIN
             INSERT INTO txn_fts(txn_fts, rowid, description, counterparty_name, addenda_text, remittance_text)
             VALUES ('delete', old.rowid, old.description, old.counterparty_name, old.addenda_text, old.remittance_text); END""",
        """CREATE TRIGGER txn_au AFTER UPDATE ON "transaction" BEGIN
             INSERT INTO txn_fts(txn_fts, rowid, description, counterparty_name, addenda_text, remittance_text)
             VALUES ('delete', old.rowid, old.description, old.counterparty_name, old.addenda_text, old.remittance_text);
             INSERT INTO txn_fts(rowid, description, counterparty_name, addenda_text, remittance_text)
             VALUES (new.rowid, new.description, new.counterparty_name, new.addenda_text, new.remittance_text); END""",
    ):
        op.execute(stmt)
    # Payees
    op.execute("""CREATE VIRTUAL TABLE payee_fts USING fts5(name, content='payee', content_rowid='rowid', tokenize='porter unicode61')""")
    op.execute("""CREATE TRIGGER payee_ai AFTER INSERT ON payee BEGIN INSERT INTO payee_fts(rowid, name) VALUES (new.rowid, new.name); END""")
    op.execute("""CREATE TRIGGER payee_ad AFTER DELETE ON payee BEGIN INSERT INTO payee_fts(payee_fts, rowid, name) VALUES ('delete', old.rowid, old.name); END""")
    op.execute("""CREATE TRIGGER payee_au AFTER UPDATE ON payee BEGIN
                  INSERT INTO payee_fts(payee_fts, rowid, name) VALUES ('delete', old.rowid, old.name);
                  INSERT INTO payee_fts(rowid, name) VALUES (new.rowid, new.name); END""")
    # Help articles (typo-tolerant search is layered on top with rapidfuzz)
    op.execute("""CREATE VIRTUAL TABLE help_fts USING fts5(title, body_md, content='help_article', content_rowid='rowid', tokenize='porter unicode61')""")
    op.execute("""CREATE TRIGGER help_ai AFTER INSERT ON help_article BEGIN INSERT INTO help_fts(rowid, title, body_md) VALUES (new.rowid, new.title, new.body_md); END""")
    op.execute("""CREATE TRIGGER help_ad AFTER DELETE ON help_article BEGIN INSERT INTO help_fts(help_fts, rowid, title, body_md) VALUES ('delete', old.rowid, old.title, old.body_md); END""")
    op.execute("""CREATE TRIGGER help_au AFTER UPDATE ON help_article BEGIN
                  INSERT INTO help_fts(help_fts, rowid, title, body_md) VALUES ('delete', old.rowid, old.title, old.body_md);
                  INSERT INTO help_fts(rowid, title, body_md) VALUES (new.rowid, new.title, new.body_md); END""")


def downgrade() -> None:
    for t in ("txn_ai", "txn_ad", "txn_au", "payee_ai", "payee_ad", "payee_au", "help_ai", "help_ad", "help_au"):
        op.execute(f"DROP TRIGGER IF EXISTS {t}")
    for t in ("txn_fts", "payee_fts", "help_fts"):
        op.execute(f"DROP TABLE IF EXISTS {t}")
