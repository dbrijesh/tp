import re, yaml
from pathlib import Path
def sub(p, old, new):
    s = open(p, encoding="utf-8").read()
    assert old in s, (p, old[:50])
    open(p, "w", encoding="utf-8").write(s.replace(old, new, 1))
H = "app/fileops/handlers.py"
sub(H, '''    elif k == "arps_exceptions":
        amap = await account_map(st.s)
        keep = []''', '''    elif k == "bank_directory":
        from app.fileops import directory
        keep = []
        for r in st.records:
            ident = (r.get("key") or "").strip().upper()
            if not directory.valid_identifier(st.iface["id"], ident):
                _add_reject(st, r.get("_no", 0), ident, r, f"{ident or '(blank)'} is not a valid {'BIC' if st.iface['id'] == 'FI-060' else '9-digit routing number'}.", "key")
            else:
                keep.append(r)
        st.records = keep
        st.counts["valid"] = len(keep)
    elif k == "arps_exceptions":
        amap = await account_map(st.s)
        keep = []''')
sub(H, '''"ach_rules_ack": _load_rule_ack, "arps_defaults"''', '''"ach_rules_ack": _load_rule_ack, "bank_directory": _load_directory, "arps_defaults"''')
sub(H, "async def _load_rule_ack(st) -> None:", '''async def _load_directory(st) -> None:  # noqa: ANN001
    from app.fileops import directory
    await directory.apply(st)


async def _load_rule_ack(st) -> None:''')
for n in (50, 59, 60):
    p = Path(f"app/fileops/catalog/FI-{n:03d}.yaml")
    d = yaml.safe_load(p.read_text(encoding="utf-8"))
    d["handler"] = "bank_directory"
    p.write_text(yaml.safe_dump(d, sort_keys=False), encoding="utf-8")
sub("app/domain/alerts/catalog.py", '    ("report.special",', '    ("directory.bank_removed", "Payments", "Bank removed from the directory", "A bank used by one of your recipients is no longer listed. New payments to it are blocked.", "warning", {}, False, "Administrators should enable this."),\n    ("report.special",')
sub("app/domain/payments/service.py", '''        bt = snapshot.get("type", "business")
        if rail in ("ach_credit", "ach_debit"):''', '''        bt = snapshot.get("type", "business")
        from app.sam import admin as sam_admin
        for ident in (snapshot.get("routing_number"), snapshot.get("bic")):  # FOPS-39: a bank the directory no longer lists cannot receive new payments
            if ident:
                await sam_admin.assert_bank_allowed(s, ident)
        if rail in ("ach_credit", "ach_debit"):''')
# samples: real identifiers, one new, one unchanged, one rename
def row(key, desc, st="OK"):
    return "D" + key.ljust(12) + "".ljust(12) + "20261102" + "0".zfill(15) + st + desc.ljust(30)[:30]
for n, idents in ((50, ["021000021", "026009593", "011401533"]), (59, ["021000021", "026009593", "011401533"]), (60, ["CHASUS33", "BOFAUS3N", "CITIUS33"])):
    names = ["Sample Bank One", "Sample Bank Two", "Sample Bank Three"]
    lines = ["H20261102" + f"FI-{n:03d}-f".ljust(8) + "0001" + "".ljust(59)]
    for i, k in zip(idents, names):
        lines.append(row(i, k).ljust(80))
    lines.append("T" + str(len(idents)).zfill(8) + "0".zfill(15) + "".ljust(56))
    for f in Path(f"seed/files/fileops/FI-{n:03d}").glob("*_good.dat"):
        f.write_text("\n".join(lines).replace("\\n", "\n") if False else "\n".join(lines) + "\n", encoding="utf-8")
