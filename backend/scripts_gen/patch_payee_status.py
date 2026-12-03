"""One-off: NOTE-18/29/34 columns on PayeeAccount and Payee. Safe to rerun."""
p = "app/models/payments.py"
s = open(p, encoding="utf-8").read()
if "prenote_sent_on" not in s:
    old = '''    account_type: Mapped[str] = mapped_column(String(10), default="checking")
    active: Mapped[bool] = mapped_column(Boolean, default=True)
'''
    new = old + '''    # NOTE-18/29/34: recipient account status, prenote tracking, allowed SEC codes, hub sync
    status: Mapped[str] = mapped_column(String(14), default="active")  # active|hold|prenote|prenote_failed
    prenote_payment_id: Mapped[str | None] = mapped_column(GUID, nullable=True)
    prenote_sent_on: Mapped[str | None] = mapped_column(String(10), nullable=True)
    prenote_matures_on: Mapped[str | None] = mapped_column(String(10), nullable=True)
    prenote_return_code: Mapped[str | None] = mapped_column(String(6), nullable=True)
    sec_codes_json: Mapped[list] = mapped_column(JSON, default=list)
    default_sec: Mapped[str | None] = mapped_column(String(4), nullable=True)
    hub_sync_status: Mapped[str] = mapped_column(String(16), default="Not required")  # Pending sync|Sent|Synced|Rejected|Not required
'''
    assert old in s
    s = s.replace(old, new, 1)
    old2 = '''    country: Mapped[str] = mapped_column(String(2), default="US")
    screening_status'''
    new2 = '''    country: Mapped[str] = mapped_column(String(2), default="US")
    code: Mapped[str | None] = mapped_column(String(30), nullable=True, index=True)  # NOTE-29 user-defined recipient code, unique per company
    short_name: Mapped[str | None] = mapped_column(String(30), nullable=True)
    screening_status'''
    assert old2 in s
    s = s.replace(old2, new2, 1)
    open(p, "w", encoding="utf-8").write(s)

p = "app/domain/payees/service.py"
s = open(p, encoding="utf-8").read()
if "RECIPIENT_ON_HOLD" not in s:
    s = s.replace('async def usable(s: AsyncSession, ctx: Ctx, payee_id: str, rail: str, payee_account_id: str | None = None) -> tuple[Payee, PayeeAccount]:',
                  'async def usable(s: AsyncSession, ctx: Ctx, payee_id: str, rail: str, payee_account_id: str | None = None, prenote: bool = False) -> tuple[Payee, PayeeAccount]:', 1)
    s = s.replace('''    ident = bank_identifier({"routing_number": acct.routing_number, "bic": acct.bic, "bank_country": acct.bank_country})
    if ident:
        key = ident[0][:8]''', '''    if acct.status == "hold":  # NOTE-18: stays on templates and lists, excluded from batches
        raise AppError("VALIDATION_ERROR", f"{p.name}'s account is on hold, so it was skipped. Set it to active to pay it.")
    if acct.status == "prenote" and not prenote:
        raise AppError("VALIDATION_ERROR", f"{p.name}'s account is waiting for its prenote to mature (ready {acct.prenote_matures_on or 'soon'}). Live payments are blocked until then.")
    if acct.status == "prenote_failed" and not prenote:
        raise AppError("VALIDATION_ERROR", f"The prenote for {p.name}'s account came back with return code {acct.prenote_return_code or 'unknown'}. Fix the account details and send a new prenote.")
    ident = bank_identifier({"routing_number": acct.routing_number, "bic": acct.bic, "bank_country": acct.bank_country})
    if ident:
        key = ident[0][:8]''', 1)
    open(p, "w", encoding="utf-8").write(s)

p = "app/domain/payments/service.py"
s = open(p, encoding="utf-8").read()
if 'body.get("is_prenote"))' not in s:
    s = s.replace('payee, acct = await payees.usable(s, ctx, body["payee_id"], rail, body.get("payee_account_id"))',
                  'payee, acct = await payees.usable(s, ctx, body["payee_id"], rail, body.get("payee_account_id"), prenote=bool(body.get("is_prenote")))', 1)
    open(p, "w", encoding="utf-8").write(s)
print("ok")
