import yaml
from pathlib import Path
def sub(p, old, new):
    s = open(p, encoding="utf-8").read()
    assert old in s, (p, old[:60])
    open(p, "w", encoding="utf-8").write(s.replace(old, new, 1))

P = "app/fileops/pospay25.py"
sub(P, '''    n = 0
    if handler == "pp_final_in":''', '''    n, total = 0, Decimal(0)
    if handler == "pp_final_in":''')
sub(P, '''"description": "Confirmed"}, lay, recs["D"]))
            n += 1''', '''"description": "Confirmed"}, lay, recs["D"]))
            n, total = n + 1, total + e.amount''')
sub(P, '''"value_date": today, **row}, lay, recs["D"]))
            n += 1''', '''"value_date": "9999-12-31" if handler == "ach_auth_in" else today, **row}, lay, recs["D"]))
            n, total = n + 1, total + row["amount"]''')
sub(P, '''"count": n + (1 if variant == "bad_trailer" else 0), "total": Decimal(0)}''', '''"count": n + (1 if variant == "bad_trailer" else 0), "total": total}''')
sub(P, "exp_s = exp.isoformat() if hasattr(exp, \"isoformat\") and exp and exp.year > 1 else None", "exp_s = exp.isoformat() if hasattr(exp, \"isoformat\") and exp and 1 < exp.year < 9999 else None")

# handlers: validation + load dispatch
H = "app/fileops/handlers.py"
sub(H, '''    elif k == "bank_directory":''', '''    elif k in ("ach_auth_in", "ach_review_in", "pp_final_in"):
        from app.fileops import pospay25
        amap = await account_map(st.s)
        keep = []
        for r in st.records:
            num, ref = (r.get("account") or "").strip(), (r.get("key") or "").strip()
            if num not in amap:
                _add_reject(st, r.get("_no", 0), num or ref, r, f"Account {num or '(blank)'} is not enrolled.", "account")
            elif k == "ach_auth_in" and (r.get("status") or "").strip().upper() not in ("AD", "CH", "DL"):
                _add_reject(st, r.get("_no", 0), ref, r, "Status must be AD (add), CH (change) or DL (delete).", "status")
            elif k == "pp_final_in" and (r.get("status") or "").strip().upper() not in pospay25.FINAL:
                _add_reject(st, r.get("_no", 0), ref, r, "Status must be PD (paid), RT (returned), DF (default applied) or CL (cleared).", "status")
            elif k == "pp_final_in" and not await pospay25.known_item(st.s, ref):
                _add_reject(st, r.get("_no", 0), ref, r, f"No exception with reference {ref} on file.", "key")
            else:
                keep.append(r)
        st.records = keep
        st.counts["valid"] = len(keep)
    elif k == "bank_directory":''')
sub(H, '''"bank_directory": _load_directory,''', '''"bank_directory": _load_directory, "ach_auth_in": _load_auth_rules, "ach_review_in": _load_review_items, "pp_final_in": _load_final,''')
sub(H, "async def _load_directory(st) -> None:  # noqa: ANN001", '''async def _load_auth_rules(st) -> None:  # noqa: ANN001
    from app.fileops import pospay25
    await pospay25.load_auth_rules(st)


async def _load_review_items(st) -> None:  # noqa: ANN001
    from app.fileops import pospay25
    await pospay25.load_review_items(st)


async def _load_final(st) -> None:  # noqa: ANN001
    from app.fileops import pospay25
    await pospay25.load_final_disposition(st)


async def _load_directory(st) -> None:  # noqa: ANN001''')
# trail when PPEXC02 loads
sub(H, '''        s.add(e)
        ids.append(e.id)
        n += 1
    st.tables = {"pp_exception": n}''', '''        from app.fileops.pospay25 import add_trail
        add_trail(e, "Received from SMS/ARP", f"Exception {ref} loaded", st.iface.get("host_file_name"))
        s.add(e)
        ids.append(e.id)
        n += 1
    st.tables = {"pp_exception": n}''')
# service dispatch
S = "app/fileops/service.py"
sub(S, '''        elif handler in ("billing_service_out",''', '''        elif handler in ("ach_review_decisions_out", "ach_auth_decisions_out"):
            from app.fileops import pospay25
            name, data, n, total = await pospay25.extract_ach_decisions(s, iface, review=handler == "ach_review_decisions_out")
        elif handler in ("billing_service_out",''')
sub(S, '''    lines, total = [], Decimal(0)
    for e in rows:
        lines.append(f"D{e.check_number or '':<12}{('P' if e.status == 'paid' else 'R'):<2}{int(e.amount * 100):015d}".ljust(80))
        total += e.amount''', '''    lines, total = [], Decimal(0)
    from app.fileops.pospay25 import add_trail
    for e in rows:
        lines.append(f"D{e.check_number or '':<12}{('P' if e.status == 'paid' else 'R'):<2}{int(e.amount * 100):015d}".ljust(80))
        total += e.amount
        if not any(t["step"].startswith("Decision sent") for t in (e.trail_json or [])):
            add_trail(e, "Decision sent", f"{'Pay' if e.status == 'paid' else 'Return'} sent to the bank on FI-068", "ISO2")''')
# sim
sub("app/fileops/sim.py", '''    elif handler == "special_report_in":''', '''    elif handler in ("ach_auth_in", "ach_review_in", "pp_final_in"):
        from app.fileops import pospay25
        fname, data = await pospay25.sample(s, iface, variant, company_id)
    elif handler == "special_report_in":''')
# yaml handler for FI-040 and FI-127/128
for n, h in ((40, "ach_review_decisions_out"), (127, "ach_auth_in"), (128, "ach_review_in")):
    p = Path(f"app/fileops/catalog/FI-{n:03d}.yaml")
    d = yaml.safe_load(p.read_text(encoding="utf-8"))
    d["handler"] = h
    p.write_text(yaml.safe_dump(d, sort_keys=False), encoding="utf-8")
