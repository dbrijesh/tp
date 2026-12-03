"""One-off: NOTE-16/17 columns on AchFilterRule, and FI-037/FI-038 handler names in the catalogue. Safe to rerun."""
import re

p = "app/models/ops.py"
s = open(p, encoding="utf-8").read()
if "rule_type" not in s:
    old = '''    sec_codes: Mapped[list] = mapped_column(JSON, default=list)
    expires_at: Mapped[str | None] = mapped_column(String(10), nullable=True)
'''
    new = old + '''    # NOTE-16/17: PEP+ authorization rules
    rule_type: Mapped[str] = mapped_column(String(10), default="any")  # single|threshold|any
    exact_amount: Mapped[Decimal | None] = mapped_column(Money, nullable=True)
    effective_date: Mapped[str | None] = mapped_column(String(10), nullable=True)
    description: Mapped[str | None] = mapped_column(String(200), nullable=True)
    approval_status: Mapped[str] = mapped_column(String(10), default="approved")  # draft|pending|approved|rejected (legacy rows are approved)
    approved_by: Mapped[str | None] = mapped_column(GUID, nullable=True)
    sync_status: Mapped[str] = mapped_column(String(20), default="Not required")  # Pending sync|Sent|Synced|Rejected by PEP+|Expired|Not required
    sync_reason: Mapped[str | None] = mapped_column(String(160), nullable=True)
    synced_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    expiry_alerted: Mapped[bool] = mapped_column(Boolean, default=False)
'''
    assert old in s
    open(p, "w", encoding="utf-8").write(s.replace(old, new, 1))

for fi, h in (("FI-037", "ach_rules_out"), ("FI-038", "ach_rules_ack")):
    q = f"app/fileops/catalog/{fi}.yaml"
    t = open(q, encoding="utf-8").read()
    t = re.sub(r"^handler: .*$", f"handler: {h}", t, count=1, flags=re.M)
    open(q, "w", encoding="utf-8").write(t)
print("ok")
