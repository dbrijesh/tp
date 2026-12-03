"""One-off: add NOTE-01/02 columns to StopPayment (kept for the record; safe to rerun)."""
p = "app/models/ops.py"
s = open(p, encoding="utf-8").read()
if "host_status" not in s:
    old = '''    fee: Mapped[Decimal | None] = mapped_column(Money, nullable=True)


# ---- Liquidity'''
    new = '''    fee: Mapped[Decimal | None] = mapped_column(Money, nullable=True)
    # NOTE-01/02: stop type, optional match fields, host lifecycle, ACH stops
    kind: Mapped[str] = mapped_column(String(8), default="single")  # single|range|multi|ach
    payee: Mapped[str | None] = mapped_column(String(120), nullable=True)
    issue_date: Mapped[str | None] = mapped_column(String(10), nullable=True)
    reason_code: Mapped[str | None] = mapped_column(String(12), nullable=True)  # lost|stolen|duplicate|disputed|other
    amount_tolerance: Mapped[Decimal | None] = mapped_column(Money, nullable=True)
    host_status: Mapped[str] = mapped_column(String(12), default="Active")  # Pending|Active|Rejected|Expired|Released|Hit
    host_reason: Mapped[str | None] = mapped_column(String(120), nullable=True)
    request_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)  # groups the lines of a multiple stop
    ach_company_id: Mapped[str | None] = mapped_column(String(10), nullable=True)
    ach_from: Mapped[str | None] = mapped_column(String(10), nullable=True)
    ach_to: Mapped[str | None] = mapped_column(String(10), nullable=True)
    hit_count: Mapped[int] = mapped_column(Integer, default=0)


# ---- Liquidity'''
    assert old in s
    open(p, "w", encoding="utf-8").write(s.replace(old, new, 1))
p = "app/api.py"
s = open(p, encoding="utf-8").read()
if "pospay.stops2" not in s:
    s = s.replace('    ("app.domain.fileops.router", ("router", "cc_router")),', '    ("app.domain.pospay.stops2", ("router",)),\n    ("app.domain.fileops.router", ("router", "cc_router")),')
    open(p, "w", encoding="utf-8").write(s)
print("ok")
