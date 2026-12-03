"""One-off: NOTE-12/15 columns on CheckIssue (ARPS state, correction link). Safe to rerun."""
p = "app/models/ops.py"
s = open(p, encoding="utf-8").read()
if "arps_status" not in s:
    old = '''    payment_id: Mapped[str | None] = mapped_column(GUID, nullable=True)
    __table_args__ = (Index("ix_checkissue_acct_num", "account_id", "check_number"),)'''
    new = '''    payment_id: Mapped[str | None] = mapped_column(GUID, nullable=True)
    arps_status: Mapped[str] = mapped_column(String(10), default="not_sent")  # not_sent|sent|acked|correction
    arps_sent_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    additional_payees: Mapped[list] = mapped_column(JSON, default=list)  # extra payee lines (NOTE-15)
    __table_args__ = (Index("ix_checkissue_acct_num", "account_id", "check_number"),)'''
    assert old in s
    open(p, "w", encoding="utf-8").write(s.replace(old, new, 1))
print("ok")
