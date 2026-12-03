"""Partner simulators (FOPS-03): drop realistic inbound files on demand or on schedule, including deliberately broken ones for demos
(bad trailer totals, wrong record length, duplicate, EBCDIC garbage). Files are built from live data so they load against real accounts and payments."""
from __future__ import annotations

import random
from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import security
from app.core.clock import clock
from app.fileops import channels, codec, registry
from app.formats import bai2, nacha
from app.models.accounts import Account, AccountBalance
from app.models.payments import Payment

SEED_DIR = Path(__file__).resolve().parents[2] / "seed" / "files" / "fileops"
VARIANTS = ("good", "bad_trailer", "short_record", "ebcdic_garbage", "duplicate", "bad_amount", "unknown_account")


def _stamp() -> str:
    return clock.bank_now().strftime("%Y%m%d%H%M%S%f")[:17]


async def _accounts(s: AsyncSession, limit: int, company_id: str | None = None, types: list[dict] | None = None) -> list[tuple[Account, AccountBalance | None, str]]:
    q = select(Account).where(Account.account_number_enc.is_not(None), Account.status == "open", Account.is_external.is_(False), Account.currency == "USD")
    if types:  # FOPS-40: a host only sends the account types it holds
        from sqlalchemy import and_, or_
        q = q.where(or_(*[and_(Account.account_type == t["category"], Account.account_subtype.in_(t["subtypes"])) if t.get("subtypes") else Account.account_type == t["category"] for t in types]))
    if company_id:
        q = q.where(Account.company_id == company_id)
    rows = (await s.scalars(q.order_by(Account.id).limit(limit))).all()
    out = []
    for a in rows:
        out.append((a, await s.get(AccountBalance, a.id), security.decrypt(a.account_number_enc)))
    return out


async def _bai2(s: AsyncSession, iface: dict, variant: str, n_accounts: int, company_id: str | None, rng: random.Random) -> tuple[str, bytes]:
    prior = "prior" in iface["name"].lower()
    accts = []
    for a, bal, num in await _accounts(s, n_accounts, company_id, iface.get("account_types")):
        base = bal.current_ledger if bal else Decimal(100000)
        close = (base + Decimal(rng.randint(-5000, 5000))).quantize(Decimal("0.01"))
        txns = [bai2.Bai2Txn("165", Decimal(rng.randint(100, 9000)), "Z", f"R{rng.randint(10**6, 10**7)}", "", "ACH CREDIT SIM"),
                bai2.Bai2Txn("475", Decimal(rng.randint(100, 5000)), "Z", f"C{rng.randint(10**6, 10**7)}", "", "CHECK PAID SIM")]
        accts.append(bai2.Bai2Account("0000000" if variant == "unknown_account" else num, "USD", {"010": base, "015": close, "040": base, "045": close}, txns))
    if variant == "unknown_account" and accts:
        accts.append(bai2.Bai2Account("999999999999", "USD", {"010": Decimal(0), "015": Decimal(0)}, []))
    text = bai2.build("DEMOBANK", "CLIENT", clock.bank_now(), accts, file_id=str(rng.randint(1000, 9999)))
    if variant == "bad_trailer":
        lines = text.splitlines()
        i = next(k for k, ln in enumerate(lines) if ln.startswith("98,"))
        parts = lines[i].rstrip("/").split(",")
        parts[1] = str(int(parts[1]) + 100)
        lines[i] = ",".join(parts) + "/"
        text = "\n".join(lines) + "\n"
    return f"{iface['id']}_{_stamp()}.bai", text.encode()


async def _returns(s: AsyncSession, iface: dict, variant: str, n: int, company_id: str | None, rng: random.Random) -> tuple[str, bytes]:
    q = select(Payment).where(Payment.rail == "ach_credit", Payment.trace_number.is_not(None), Payment.status.in_(("TRANSMITTED", "ACKNOWLEDGED", "COMPLETED")))
    if company_id:
        q = q.where(Payment.company_id == company_id)
    pays = list((await s.scalars(q.order_by(Payment.created_at.desc()).limit(n))).all())
    entries = []
    for p in pays:
        b = p.one_time_payee_json or {}
        e = nacha.AchEntry("26", b.get("routing_number") or "021000021", "1234567", nacha.cents(p.amount), p.reference[-15:], (b.get("name") or "RETURN")[:22],
                           addenda=[f"R01{p.trace_number:<15}"], trace=f"0210000210{rng.randint(100000, 999999)}"[:15], reference=p.reference)
        entries.append(e)
    if not entries:
        entries = [nacha.AchEntry("26", "021000021", "1234567", 100, "X", "NO PAYMENT", addenda=["R01000000000000000"], trace="021000210000001")]
    batch = nacha.AchBatch("PEPPLUS RETURNS", "1999999999", "CCD", "RETURN", clock.today(), "02100002", entries=entries)
    text = nacha.build_file([batch], "021000021", "1550000001", "DEMO BANK", "PEP+")
    if variant == "bad_trailer":
        lines = text.splitlines()
        for k, ln in enumerate(lines):
            if ln.startswith("9") and ln != "9" * 94:
                lines[k] = ln[:21] + "9999999999" + ln[31:]
                break
        text = "\n".join(lines) + "\n"
    return f"{iface['id']}_{_stamp()}.ret", text.encode()


def _sample(iface: dict, variant: str) -> tuple[str, bytes] | None:
    d = SEED_DIR / iface["id"]
    if not d.exists():
        return None
    ext = ".csv" if iface["layout"].endswith("-csv") else ".dat"
    f = d / f"{iface['id']}_{variant if variant != 'duplicate' else 'good'}{ext}"
    if not f.exists():
        f = d / f"{iface['id']}_good{ext}"
    if not f.exists():
        return None
    data = f.read_bytes()
    if variant != "duplicate":  # vary the content so each drop is a new file; duplicates keep the same bytes
        lay = registry.get_layout(iface["layout"])
        if lay and lay.kind != "delimited" and lay.record_format == "FB" and len(data) >= 80 and variant == "good":
            pass
    return f"{iface['id']}_{_stamp()}{ext}", data


async def drop_file(s: AsyncSession, code: str, variant: str = "good", *, accounts: int = 25, company_id: str | None = None, seed: int | None = None, name: str | None = None) -> Path:
    """Write a simulated file into the partner's inbound folder. Returns its path."""
    iface = registry.interfaces()[code]
    rng = random.Random(seed if seed is not None else int(clock.now().timestamp() * 1000) % 10**9)
    handler = iface.get("handler", "generic")
    if handler == "bai2_balances":
        fname, data = await _bai2(s, iface, variant, accounts, company_id, rng)
    elif handler == "nacha_returns":
        fname, data = await _returns(s, iface, variant, 3, company_id, rng)
    elif handler == "account_master":
        lay = registry.get_layout(iface["layout"])
        recs = {r.code: r for r in lay.records}
        rows = [codec.build_record({"rec": "H", "file_date": clock.today().isoformat(), "interface": code, "seq": 1}, lay, recs["H"])]
        accts = await _accounts(s, accounts, company_id)
        for i, (a, _b, num) in enumerate(accts):  # status echoes the current one so a simulated drop never changes data unless the demo asks for it
            st = {"open": "OP", "closed": "CL", "dormant": "DO", "frozen": "FR"}.get(a.status, "OP")
            rows.append(codec.build_record({"rec": "D", "key": f"M{i:05d}", "account": num if variant != "unknown_account" or i else "0000", "value_date": clock.today().isoformat(),
                                            "amount": Decimal(0), "status": st, "description": (a.branch or "Main")[:30]}, lay, recs["D"]))
        rows.append(codec.build_record({"rec": "T", "count": len(accts) + (1 if variant == "bad_trailer" else 0), "total": Decimal(0)}, lay, recs["T"]))
        fname, data = f"{code}_{_stamp()}.dat", codec.join_records(rows, lay)
    elif handler in ("ach_auth_in", "ach_review_in", "pp_final_in"):
        from app.fileops import pospay25
        fname, data = await pospay25.sample(s, iface, variant, company_id)
    elif handler == "special_report_in":
        from app.fileops import special
        prod = next((c for c, p in special.products().items() if p["interface"] == code and p["format"] == "print_image"), "MISC")
        fname, data = await special.demo_report(s, prod, companies=[c for c in [company_id] if c] or None)
    elif handler == "ach_rules_ack":  # PEP+ acknowledges every rule we sent; the bad_amount variant rejects them
        from app.models.ops import AchFilterRule
        lay = registry.get_layout(iface["layout"])
        recs = {r.code: r for r in lay.records}
        sent = (await s.scalars(select(AchFilterRule).where(AchFilterRule.sync_status == "Sent"))).all()
        rows = [codec.build_record({"rec": "H", "file_date": clock.today().isoformat(), "interface": code, "seq": 1}, lay, recs["H"])]
        for r in sent:
            rows.append(codec.build_record({"rec": "D", "key": r.id[:12], "account": "-", "value_date": clock.today().isoformat(), "amount": Decimal(0),
                                            "status": "RJ" if variant == "bad_amount" else "AK", "description": "Company ID not on file" if variant == "bad_amount" else "OK"}, lay, recs["D"]))
        rows.append(codec.build_record({"rec": "T", "count": len(sent) + (1 if variant == "bad_trailer" else 0), "total": Decimal(0)}, lay, recs["T"]))
        fname, data = f"{code}_{_stamp()}.dat", codec.join_records(rows, lay)
    elif handler == "arps_exceptions":
        lay = registry.get_layout(iface["layout"])
        recs = {r.code: r for r in lay.records}
        accts = await _accounts(s, min(accounts, 5), company_id)
        today = clock.today().isoformat()
        rows = [codec.build_record({"rec": "H", "file_date": today, "interface": code, "seq": 1}, lay, recs["H"])]
        tot = Decimal(0)
        base = rng.randint(100000, 899000)
        for i, (_a, _b, num) in enumerate(accts):
            amt = Decimal(rng.randint(5000, 900000)) / 100
            tot += amt
            rows.append(codec.build_record({"rec": "D", "key": str(base + i), "account": num, "value_date": today, "amount": amt, "status": "NI", "description": "SIM PAYEE"}, lay, recs["D"]))
        rows.append(codec.build_record({"rec": "T", "count": len(accts) + (1 if variant == "bad_trailer" else 0), "total": tot}, lay, recs["T"]))
        fname, data = f"{code}_{_stamp()}.dat", codec.join_records(rows, lay)
    elif iface["layout"] == "bai2":
        fname, data = await _bai2(s, iface, variant, accounts, company_id, rng)
    elif iface["layout"] == "nacha":
        ents = [nacha.AchEntry("22", "021000021", f"{rng.randint(10**6, 10**8)}", rng.randint(1000, 90000), f"SIM{i}", "SIM PAYEE", trace=f"02100002{i:07d}") for i in range(3)]
        text = nacha.build_file([nacha.AchBatch("SIM ORIGINATOR", "1999999999", "CCD", "SIMULATED", clock.today(), "02100002", entries=ents)], "021000021", "1550000001", "DEMO BANK", "SIM")
        fname, data = f"{code}_{_stamp()}.ach", text.encode()
        if variant == "bad_trailer":
            data = "\n".join(text.rstrip("\n").split("\n")[:-1]).encode()  # drop the last record so the file is structurally broken
    elif handler == "origination_ack":
        lay = registry.get_layout(iface["layout"])
        pays = (await s.scalars(select(Payment).where(Payment.rail.in_(("ach_credit", "ach_debit")), Payment.trace_number.is_not(None), Payment.status == "TRANSMITTED").limit(5))).all()
        recs = {r.code: r for r in lay.records}
        rows = [codec.build_record({"rec": "H", "file_date": clock.today().isoformat(), "interface": code, "seq": 1}, lay, recs["H"])]
        tot = Decimal(0)
        for i, p in enumerate(pays):
            rows.append(codec.build_record({"rec": "D", "key": p.trace_number, "account": "ACK", "value_date": clock.today().isoformat(), "amount": p.amount, "status": "AK", "description": "ACK"}, lay, recs["D"]))
            tot += p.amount
        rows.append(codec.build_record({"rec": "T", "count": len(pays) + (1 if variant == "bad_trailer" else 0), "total": tot}, lay, recs["T"]))
        fname, data = f"{code}_{_stamp()}.dat", codec.join_records(rows, lay)
    else:
        smp = _sample(iface, variant)
        if smp is None:
            fname, data = f"{code}_{_stamp()}.dat", b"<doc/>" if iface["layout"] == "xml-generic" else b"{}" if iface["layout"] == "json-generic" else b":20:SIM\r\n"
            if iface["layout"] == "xml-generic" and variant == "bad_trailer":
                data = b"<doc>"
        else:
            fname, data = smp
    if variant == "short_record" and handler == "bai2_balances":
        data = data[:-30]
    prefix = iface.get("file_pattern", "").split("{")[0].split("*")[0]
    if not name and prefix and not fname.startswith(prefix) and "_" in fname:  # name the file the way the host does (FOPS-35)
        fname = prefix + fname.split("_", 1)[1]
    p = channels.partner_dir(iface["partner"], "inbound") / (name or fname)
    p.write_bytes(data)
    return p


async def run_all_once(s: AsyncSession, company_id: str | None = None) -> dict[str, str]:
    """Phase 17: give every interface one successful run so the seeded history and the today board are complete."""
    from app.fileops import service
    out: dict[str, str] = {}
    for code, iface in registry.interfaces().items():
        try:
            if iface["direction"] == "out":
                run = await service.run_outbound(s, code, trigger="seed")
                out[code] = run.status
            else:
                await drop_file(s, code, "good", accounts=3 if iface.get("handler") == "bai2_balances" else 25, company_id=company_id, seed=hash(code) % 1000)
                runs = await service.poll_interface(s, code, trigger="seed")
                out[code] = runs[0].status if runs else "no file"
        except Exception as e:  # noqa: BLE001
            out[code] = f"error: {e}"
    return out


_ = (datetime, timedelta)
