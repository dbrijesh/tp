import re


def sub(p, old, new):
    s = open(p, encoding="utf-8").read()
    assert old in s, (p, old[:60])
    open(p, "w", encoding="utf-8").write(s.replace(old, new, 1))


svc = "app/domain/payments/service.py"
sub(svc, '    col["one_time_payee_json"] = snapshot\n    # ---- addenda (tax, child support, CTX)',
    '''    # ---- NOTE-20: optional intermediary bank for a wire (BIC or ABA, name, account at the intermediary). Kept on the payment so a saved payee's own details are not changed.
    inter = body["intermediary"] if "intermediary" in body else ((existing.behaviour_json or {}).get("intermediary") if existing else None)
    if inter:
        if rail not in ("wire_domestic", "wire_intl"):
            raise AppError("VALIDATION_ERROR", "An intermediary bank can only be added to a wire.")
        bic, aba = (inter.get("bic") or "").strip().upper(), (inter.get("aba") or "").strip()
        if not bic and not aba:
            raise AppError("VALIDATION_ERROR", "Enter the intermediary bank's SWIFT BIC or ABA routing number.", {"fields": [{"field": "intermediary", "message": "BIC or ABA needed"}]})
        if bic and not re.fullmatch(r"[A-Z]{4}[A-Z]{2}[A-Z0-9]{2}([A-Z0-9]{3})?", bic):
            raise AppError("VALIDATION_ERROR", "The intermediary BIC must be 8 or 11 letters and digits, for example CHASUS33.", {"fields": [{"field": "intermediary", "message": "Invalid BIC"}]})
        if aba and not re.fullmatch(r"\\d{9}", aba):
            raise AppError("VALIDATION_ERROR", "The intermediary ABA routing number must be 9 digits.", {"fields": [{"field": "intermediary", "message": "Invalid ABA"}]})
        inter = {"bic": bic or None, "aba": aba or None, "name": (inter.get("name") or "").strip()[:35] or None, "account": (inter.get("account") or "").strip()[:34] or None}
        snapshot = {**snapshot, "intermediary_bic": bic or snapshot.get("intermediary_bic"), "intermediary_aba": aba or None, "intermediary_name": inter["name"], "intermediary_account": inter["account"]}
    beh = {**((existing.behaviour_json or {}) if existing else {})}
    if inter:
        beh["intermediary"] = inter
    else:
        beh.pop("intermediary", None)
    col["behaviour_json"] = beh
    col["one_time_payee_json"] = snapshot
    # ---- addenda (tax, child support, CTX)''')
sub(svc, 'behaviour_json=body.get("behaviour") or {}, duplicate_override_reason=body.get("duplicate_override_reason"), **col)',
    'duplicate_override_reason=body.get("duplicate_override_reason"), **{**col, "behaviour_json": {**(body.get("behaviour") or {}), **col.get("behaviour_json", {})}})')
s = open(svc, encoding="utf-8").read()
if not re.search(r"^import re$", s, re.M):
    s = s.replace("import uuid\n", "import re\nimport uuid\n", 1)
    open(svc, "w", encoding="utf-8").write(s)

rt = "app/domain/payments/router.py"
s = open(rt, encoding="utf-8").read()
s = s.replace("    payee_name: str | None = None\n", "    payee_name: str | None = None\n    intermediary: dict | None = None\n", 1)
s = s.replace("    attachments: list[dict] | None = None\n", "    attachments: list[dict] | None = None\n    intermediary: dict | None = None\n", 1)
open(rt, "w", encoding="utf-8").write(s)

# wire message: ISO intermediary agent can carry the ABA, and MT103 56A uses the BIC (a clearing code goes in 56C style: /FW<ABA>)
sub("app/domain/payments/messages.py", 'intermediary=iso.Agent(bic=b["intermediary_bic"]) if b.get("intermediary_bic") else None,',
    'intermediary=iso.Agent(bic=b.get("intermediary_bic"), aba=b.get("intermediary_aba")) if (b.get("intermediary_bic") or b.get("intermediary_aba")) else None,')
