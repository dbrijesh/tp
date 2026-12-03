def sub(p, old, new):
    s = open(p, encoding="utf-8").read()
    assert old in s, (p, old[:60])
    open(p, "w", encoding="utf-8").write(s.replace(old, new, 1))
sub("app/fileops/pospay25.py", '    host = iface["host_file_name"]\n', '    host = iface.get("host_file_name") or iface["id"]\n')
S = "app/domain/pospay/service.py"
sub(S, '"EXPIRED_AUTH": "The originator\'s authorisation has expired."}', '"EXPIRED_AUTH": "The originator\'s authorisation has expired.", "POSTED_REVIEW": "The bank already posted this ACH debit. Accept it, or return it before the cut-off."}')
sub(S, '''    if decision == "return" and not reason and not system:
        raise AppError("VALIDATION_ERROR", "Choose a return reason.")''', '''    if decision == "return" and not reason and not system:
        raise AppError("VALIDATION_ERROR", "Choose a return reason.")
    if decision == "return" and "POSTED_REVIEW" in (exc.reason_codes or []) and not system and not re.match(r"^R\d{2}$", reason or ""):
        raise AppError("VALIDATION_ERROR", "Choose a Nacha return code for this item, such as R10 or R29.")''')
sub(S, '''    else:  # ACH
        if decision == "pay":''', '''    elif "POSTED_REVIEW" in (exc.reason_codes or []):  # FI-128: the entry is already on the account, so accepting changes nothing and returning reverses it
        if decision == "return":
            await core_banking.post(s, account_id=acct.id, dc="C", amount=exc.amount, rail="return", bai_code="399", description=f"ACH DEBIT RETURNED {reason or 'R29'} {exc.originator_name}"[:240], sec_code=exc.sec_code,
                                    rail_subtype=reason or "R29", ach_company_name=exc.originator_name, ach_company_id=exc.originator_company_id, counterparty_name=exc.originator_name, category="Vendor payment", notify=False)
    else:  # ACH
        if decision == "pay":''')
sub(S, '''    exc.status = status_override or ("paid" if decision == "pay" else "returned")
''', '''    exc.status = status_override or ("paid" if decision == "pay" else "returned")
    from app.fileops.pospay25 import add_trail
    add_trail(exc, "Default applied" if status_override else "Decision made", f"{'Pay' if decision == 'pay' else 'Return'}{(' (' + reason + ')') if reason and decision == 'return' else ''}", "Portal")
''')
R = "app/domain/pospay/router.py"
sub(R, "        stmt = stmt.where(PPException.kind == kind)\n", "        stmt = stmt.where(PPException.kind == kind)\n    if review is True:\n        stmt = stmt.where(__import__(\"app.fileops.pospay25\", fromlist=[\"x\"]).review_only())\n    elif review is False:\n        stmt = stmt.where(~__import__(\"app.fileops.pospay25\", fromlist=[\"x\"]).review_only())\n")
