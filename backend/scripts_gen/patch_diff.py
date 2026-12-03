def sub(p, old, new):
    s = open(p, encoding="utf-8").read()
    assert old in s, (p, old)
    open(p, "w", encoding="utf-8").write(s.replace(old, new, 1))


SVC = '''

# ---- NOTE-30: side-by-side review of a pending change ---------------------------------------------------------------------------------
LABELS = {"name": "Name", "type": "Type", "email": "Email", "tax_id": "Tax ID", "routing_number": "Routing number", "bic": "SWIFT/BIC", "iban": "IBAN", "local_clearing_code": "Clearing code", "bank_name": "Bank name",
          "bank_country": "Bank country", "intermediary_bic": "Intermediary bank", "currency": "Currency", "rail_set": "Used for", "account_number": "Account number"}
BANK_FIELDS = ("routing_number", "bic", "iban", "local_clearing_code", "bank_name", "bank_country", "intermediary_bic", "currency", "rail_set")


def _mask_tail(v: str | None) -> str | None:
    return f"\\u2022\\u2022\\u2022\\u2022{v[-4:]}" if v else None


async def review(s: AsyncSession, p: Payee) -> dict:
    """What a change would alter, side by side, with bank-detail changes flagged. Account and tax numbers are shown masked."""
    chg = p.pending_change_json or {}
    rows: list[dict] = []
    if chg.get("action") == "create":
        return {"kind": "new", "changes": [], "verification": p.verification_json or {}, "request_id": chg.get("request_id"), "cool_off_hours": None, "bank_details_change": False}
    payload = chg.get("payload") or {}
    for k in ("name", "type", "email"):
        if payload.get(k) is not None and payload[k] != getattr(p, k):
            rows.append({"field": k, "label": LABELS[k], "current": getattr(p, k), "proposed": payload[k], "bank_detail": False})
    if payload.get("tax_id") is not None:
        rows.append({"field": "tax_id", "label": LABELS["tax_id"], "current": _mask_tail(getattr(p, "tax_id", None)) or None, "proposed": _mask_tail(payload["tax_id"]), "bank_detail": False})
    for k, v in (payload.get("address") or {}).items():
        cur = (p.address_json or {}).get(k)
        if v != cur:
            rows.append({"field": f"address.{k}", "label": f"Address: {k.replace('_', ' ')}", "current": cur, "proposed": v, "bank_detail": False})
    for ch in payload.get("accounts", []):
        acct = await s.get(PayeeAccount, ch["id"]) if ch.get("id") else None
        who = f"Account \\u2022\\u2022\\u2022\\u2022{acct.last4}" if acct else "New account"
        if acct is not None and acct.payee_id != p.id:
            continue
        if ch.get("remove"):
            rows.append({"field": "account", "label": who, "current": "In use", "proposed": "Removed", "bank_detail": True})
            continue
        if acct is None:
            rows.append({"field": "account", "label": who, "current": None, "proposed": f"{ch.get('bank_name') or ch.get('bic') or ch.get('routing_number') or 'New bank'} {_mask_tail(ch.get('account_number') or ch.get('iban')) or ''}".strip(), "bank_detail": True})
            continue
        for k in BANK_FIELDS:
            if ch.get(k) is not None and getattr(acct, k) != ch[k]:
                cur, new = getattr(acct, k), ch[k]
                if k == "iban":
                    cur, new = _mask_tail(cur), _mask_tail(new)
                rows.append({"field": f"{acct.id}.{k}", "label": f"{who}: {LABELS[k]}", "current": cur, "proposed": new, "bank_detail": True})
        if ch.get("account_number"):
            rows.append({"field": f"{acct.id}.account_number", "label": f"{who}: {LABELS['account_number']}", "current": _mask_tail(f"x{acct.last4}"), "proposed": _mask_tail(ch["account_number"]), "bank_detail": True})
    from app.models.identity import Company

    company = await s.get(Company, p.company_id)
    bank = any(r["bank_detail"] for r in rows)
    return {"kind": "change", "changes": rows, "bank_details_change": bank, "cool_off_hours": int((company.settings_json or {}).get("payee_cool_off_hours", 24)) if bank else None,
            "verification": p.verification_json or {}, "request_id": chg.get("request_id")}
'''
s = open("app/domain/payees/service.py", encoding="utf-8").read()
if "async def review" not in s:
    open("app/domain/payees/service.py", "w", encoding="utf-8").write(s.rstrip("\n") + "\n" + SVC)

ROUTE = '''@router.get("/payees/{pid}/review")
async def payee_review(pid: str, ctx: Ctx = Depends(require("payees.view")), db: AsyncSession = Depends(get_db, scope="function")):
    """NOTE-30: what an approver sees for a waiting recipient change: each field, before and after, with bank-detail changes marked and the cool-off that will follow."""
    p = await get_scoped(db, ctx, Payee, pid)
    if not p.pending_change_json:
        raise AppError("NOT_FOUND", "This recipient has no change waiting for approval.")
    return {"payee": p.name, **await svc.review(db, p)}


@router.patch("/payees/{pid}")'''
s = open("app/domain/payees/router.py", encoding="utf-8").read()
if "payee_review" not in s:
    open("app/domain/payees/router.py", "w", encoding="utf-8").write(s.replace('@router.patch("/payees/{pid}")', ROUTE, 1))
