import yaml
from pathlib import Path

def sub(p, old, new):
    s = open(p, encoding="utf-8").read()
    assert old in s, (p, old[:60])
    open(p, "w", encoding="utf-8").write(s.replace(old, new, 1))

# 1. interface config: allowed account types per BAI2 interface (FOPS-40)
DDA = [{"category": "demand_deposit"}, {"category": "structured"}, {"category": "consumer", "subtypes": ["personal_checking"]}]
SAV = [{"category": "savings_investment", "subtypes": ["business_savings", "ecr", "repo_sweep"]}, {"category": "consumer", "subtypes": ["personal_savings"]}]
IMMA = [{"category": "savings_investment", "subtypes": ["mmda", "sweep_investment_mmf"]}]
CRED = [{"category": "credit"}]
CD = [{"category": "savings_investment", "subtypes": ["time_deposit"]}]
ROUTING = {1: DDA, 2: DDA, 3: SAV, 4: SAV, 5: CRED, 6: CRED, 7: CD, 141: IMMA, 142: IMMA}
for n, types in ROUTING.items():
    p = Path(f"app/fileops/catalog/FI-{n:03d}.yaml") if n < 100 else Path(f"app/fileops/catalog/FI-{n}.yaml")
    d = yaml.safe_load(p.read_text(encoding="utf-8"))
    d["account_types"] = types
    d["account_type_routing"] = True
    p.write_text(yaml.safe_dump(d, sort_keys=False), encoding="utf-8")

# 2. validation: wrong account type goes to the repair queue; counts per type are kept on the run
h = "app/fileops/handlers.py"
sub(h, '''def _kind(st) -> str:  # noqa: ANN001''', '''async def account_type_map(s: AsyncSession) -> dict[str, tuple[str, str]]:
    return {aid: (cat, sub) for aid, cat, sub in (await s.execute(select(Account.id, Account.account_type, Account.account_subtype))).all()}


def type_allowed(iface: dict, cat: str, sub: str) -> bool:
    """FOPS-40: does this account type belong in this interface's file? Interfaces with no `account_types` accept any."""
    allowed = iface.get("account_types")
    if not allowed:
        return True
    return any(a["category"] == cat and (not a.get("subtypes") or sub in a["subtypes"]) for a in allowed)


def type_label(iface: dict) -> str:
    return ", ".join((" / ".join(a.get("subtypes") or [a["category"]])).replace("_", " ") for a in iface.get("account_types", []))


def _kind(st) -> str:  # noqa: ANN001''')
sub(h, '''        amap = await account_map(st.s)
        keep = []
        for r in st.records:
            num = (r.get("account") or r.get("account_number") or "").strip()
            if num in amap:
                keep.append(r)
            else:
                _add_reject(st, r.get("_no", 0), num or r.get("_raw", ""), r, f"Account {num or '(blank)'} is not on file for any enrolled client.", "account")
        st.records = keep
        st.counts["valid"] = len(keep)''', '''        amap = await account_map(st.s)
        tmap = await account_type_map(st.s) if st.iface.get("account_types") or k == "bai2_balances" else {}
        keep = []
        by_type: dict[str, int] = {}
        for r in st.records:
            num = (r.get("account") or r.get("account_number") or "").strip()
            if num not in amap:
                _add_reject(st, r.get("_no", 0), num or r.get("_raw", ""), r, f"Account {num or '(blank)'} is not on file for any enrolled client.", "account")
                continue
            cat, sub = tmap.get(amap[num], ("", ""))
            if k == "bai2_balances" and not type_allowed(st.iface, cat, sub):
                _add_reject(st, r.get("_no", 0), num, r, f"Account {num} is a {sub.replace('_', ' ')} account. This file is for {type_label(st.iface)} accounts only. Check which host sent it.", "account_type")
                continue
            by_type[f"{cat}/{sub}"] = by_type.get(f"{cat}/{sub}", 0) + 1
            keep.append(r)
        st.records = keep
        st.counts["valid"] = len(keep)
        if by_type:
            st.counts["by_account_type"] = by_type''')

# 3. simulator: only pick accounts of the right types
s_ = "app/fileops/sim.py"
sub(s_, '''async def _accounts(s: AsyncSession, limit: int, company_id: str | None = None) -> list[tuple[Account, AccountBalance | None, str]]:
    q = select(Account).where(Account.account_number_enc.is_not(None), Account.status == "open", Account.is_external.is_(False), Account.currency == "USD")''', '''async def _accounts(s: AsyncSession, limit: int, company_id: str | None = None, types: list[dict] | None = None) -> list[tuple[Account, AccountBalance | None, str]]:
    q = select(Account).where(Account.account_number_enc.is_not(None), Account.status == "open", Account.is_external.is_(False), Account.currency == "USD")
    if types:  # FOPS-40: a host only sends the account types it holds
        from sqlalchemy import and_, or_
        q = q.where(or_(*[and_(Account.account_type == t["category"], Account.account_subtype.in_(t["subtypes"])) if t.get("subtypes") else Account.account_type == t["category"] for t in types]))''')
sub(s_, "for a, bal, num in await _accounts(s, n_accounts, company_id):", "for a, bal, num in await _accounts(s, n_accounts, company_id, iface.get(\"account_types\")):")
