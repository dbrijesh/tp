"""Generates FileOps catalogue data from docs/SPEC_ENHANCEMENTS.md section 5.7/5.8: FI-*.yaml, BJ-*.yaml, layouts, partners.yaml and sample files (good + broken).
The YAML is the source of truth after generation; edit freely. Run: .venv/Scripts/python scripts_gen/gen_fileops.py"""
from __future__ import annotations

import hashlib
import re
import sys
from datetime import date
from decimal import Decimal
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from app.fileops import codec  # noqa: E402

SPEC = ROOT.parent / "docs" / "SPEC_ENHANCEMENTS.md"
APP = ROOT / "app" / "fileops"
SEED = ROOT / "seed" / "files" / "fileops"

BAI_FIS = {1, 2, 3, 4, 5, 6, 7, 22, 23, 31}
HANDLERS = {**{n: "bai2_balances" for n in BAI_FIS}, 8: "account_master", 9: "account_master", 10: "account_master", 32: "nacha_out", 33: "origination_ack", 34: "nacha_returns",
            67: "arps_exceptions", 68: "arps_decisions_out", 69: "arps_defaults", 70: "arps_paid", 126: "personnel_feed"}
REVERSIBLE = {1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 22, 23, 34, 67, 70}
CONTACTS = {"MF": "Mainframe operations", "PEP": "ACH operations", "Pay": "Wire operations", "ARPS": "Positive pay operations", "Titan": "Image archive team", "TIBCO": "Integration team"}


def rows(section_start: str) -> list[list[str]]:
    out = []
    for ln in SPEC.read_text(encoding="utf-8").splitlines():
        m = re.match(rf"\|\s*({section_start}\d+)\s*\|(.*)\|\s*$", ln)
        if m:
            out.append([m.group(1)] + [c.strip() for c in m.group(2).split("|")])
    return out


def slug(s: str) -> str:
    return re.sub(r"[^A-Z0-9]+", "_", s.upper()).strip("_")


def parse_schedule(txt: str) -> tuple[dict, dict | None]:
    t = txt.strip()
    times = re.findall(r"\b(\d{1,2}):(\d{2})\b", t)
    tl = [f"{int(h):02d}:{m}" for h, m in times]
    sla = None
    sm = re.search(r"SLA\s+(\d{1,2}:\d{2})", t)
    if sm:
        sla = {"latest": sm.group(1)}
        t = re.sub(r",?\s*SLA\s+\d{1,2}:\d{2}", "", t)
        tl = [x for x in tl if x != sm.group(1).rjust(5, "0")]
    low = t.lower()
    bd = "business day" in low or "bd" in low.split()
    s: dict = {"business_days_only": bd}
    mi = re.search(r"every\s+(\d+)\s*(min|s|h)", low)
    if "real time" in low or low.startswith(("event", "on arrival", "on request", "on approval", "after ", "with fi", "per schedule", "configurable", "on client", "within")) or "event" in low and not tl:
        s.update(kind="event", times=[])
        deps = re.findall(r"(FI-\d+|BJ-\d+)", t)
        if deps:
            s["after"] = deps
    elif low.startswith("release windows") or (len(tl) > 2 and not mi):
        s.update(kind="windows", times=tl)
    elif mi:
        n, unit = int(mi.group(1)), mi.group(2)
        mins = n if unit == "min" else (n * 60 if unit == "h" else max(1, n // 60) if n >= 60 else 1)
        s.update(kind="intraday", interval_min=mins, window=tl[:2] if len(tl) >= 2 else ["00:00", "23:59"])
    elif "hourly" in low:
        s.update(kind="intraday", interval_min=60, window=tl[:2] if len(tl) >= 2 else ["07:00", "18:00"])
    elif "monthly" in low:
        bdn = re.search(r"bd\s*(\d+)", low)
        s.update(kind="monthly", nth_business_day=int(bdn.group(1)) if bdn else 1, times=tl[:1] or ["03:00"])
    elif "weekly" in low:
        day = re.search(r"\b(mon|tue|wed|thu|fri|sat|sun)\b", low)
        s.update(kind="weekly", weekday=day.group(1) if day else "mon", times=tl[:1] or ["03:00"])
    elif tl:
        s.update(kind="daily", times=tl[:1] if len(tl) == 1 else tl)
    elif "eod" in low:
        s.update(kind="daily", times=["20:00"])
    elif "daily" in low:
        s.update(kind="daily", times=["02:00"])
    elif "every minute" in low:
        s.update(kind="intraday", interval_min=1, window=["00:00", "23:59"])
    else:
        s.update(kind="event", times=[])
    if s.get("kind") == "daily" and not sla:
        base = s["times"][0]
        h, m = int(base[:2]), int(base[3:])
        sla = {"latest": f"{(h * 60 + m + 30) // 60 % 24:02d}:{(h * 60 + m + 30) % 60:02d}"}
    return s, sla


# ---- layouts -----------------------------------------------------------------------------------------------------
def generic_layout(code: str, kind: str) -> dict:
    ebc = kind == "ebcdic"
    enc = "cp037" if ebc else "ascii"
    amt = {"name": "amount", "start": 33, "length": 7, "type": "packed", "scale": 2, "required": True, "target": "amount"} if ebc else \
          {"name": "amount", "start": 33, "length": 15, "type": "numeric", "scale": 2, "required": True, "target": "amount"}
    s0 = 40 if ebc else 48
    tot = {"name": "total", "start": 9, "length": 8, "type": "packed", "scale": 2} if ebc else {"name": "total", "start": 9, "length": 15, "type": "numeric", "scale": 2}
    return {"code": code, "kind": kind, "encoding": enc, "record_format": "FB" if ebc else "LF", "record_length": 80, "version": 1,
            "trailer": {"record": "T", "count_field": "count", "amount_field": "total", "amount_source": "amount"},
            "records": [
                {"code": "H", "name": "Header", "match_start": 0, "match_value": "H", "match_len": 1, "length": 80, "fields": [
                    {"name": "rec", "start": 0, "length": 1}, {"name": "file_date", "start": 1, "length": 8, "type": "date", "date_format": "CCYYMMDD", "required": True},
                    {"name": "interface", "start": 9, "length": 8}, {"name": "seq", "start": 17, "length": 4, "type": "numeric"}]},
                {"code": "D", "name": "Detail", "match_start": 0, "match_value": "D", "match_len": 1, "length": 80, "fields": [
                    {"name": "rec", "start": 0, "length": 1}, {"name": "key", "start": 1, "length": 12, "required": True, "target": "reference"},
                    {"name": "account", "start": 13, "length": 12, "required": True, "target": "account_number"},
                    {"name": "value_date", "start": 25, "length": 8, "type": "date", "date_format": "CCYYMMDD", "required": True}, amt,
                    {"name": "status", "start": s0, "length": 2}, {"name": "description", "start": s0 + 2, "length": 30, "target": "description"}]},
                {"code": "T", "name": "Trailer", "match_start": 0, "match_value": "T", "match_len": 1, "length": 80, "fields": [
                    {"name": "rec", "start": 0, "length": 1}, {"name": "count", "start": 1, "length": 8, "type": "numeric"}, tot]}]}


def delimited_layout(code: str) -> dict:
    return {"code": code, "kind": "delimited", "encoding": "ascii", "record_format": "LF", "delimiter": ",", "header_rows": 1, "version": 1,
            "trailer": None, "records": [{"code": "D", "name": "Detail", "fields": [
                {"name": "key", "index": 0, "required": True, "target": "reference"}, {"name": "account", "index": 1, "required": True, "target": "account_number"},
                {"name": "value_date", "index": 2, "type": "date", "date_format": "CCYYMMDD", "required": True},
                {"name": "amount", "index": 3, "type": "amount", "required": True, "target": "amount"}, {"name": "status", "index": 4},
                {"name": "description", "index": 5, "target": "description"}]}]}


def build_sample(layout: dict, n: int = 6, variant: str = "good", seed: int = 1) -> bytes:
    lay = codec.Layout.from_dict(layout)
    if layout["kind"] == "delimited":
        lines = ["key,account,value_date,amount,status,description"]
        for i in range(n):
            lines.append(f"K{seed}{i:05d},ACCT{seed:04d}{i:04d},20261102,{(i + 1) * 1250}.{i:02d},OK,Sample item {i + 1}")
        if variant == "bad_amount":
            lines[2] = lines[2].replace(lines[2].split(",")[3], "12x4")
        return ("\n".join(lines) + "\n").encode()
    recs = {r.code: r for r in lay.records}
    out, total = [], Decimal(0)
    out.append(codec.build_record({"rec": "H", "file_date": "2026-11-02", "interface": layout["code"][:8], "seq": 1}, lay, recs["H"]))
    for i in range(n):
        amt = Decimal((i + 1) * 1250) + Decimal(i) / 100
        total += amt
        out.append(codec.build_record({"rec": "D", "key": f"K{seed}{i:05d}", "account": f"ACCT{seed:04d}{i:04d}", "value_date": "2026-11-02", "amount": amt, "status": "OK", "description": f"Sample item {i + 1}"}, lay, recs["D"]))
    cnt = n + (1 if variant == "bad_trailer" else 0)
    out.append(codec.build_record({"rec": "T", "count": cnt, "total": total}, lay, recs["T"]))
    if variant == "short_record":
        out[2] = out[2][:60]
    if variant == "ebcdic_garbage" and layout["kind"] == "ebcdic":
        out[2] = bytes([0x7F, 0x00, 0xFF]) + out[2][3:]
    return codec.join_records(out, lay)


def main() -> None:
    (APP / "catalog").mkdir(parents=True, exist_ok=True)
    (APP / "layouts").mkdir(exist_ok=True)
    (APP / "jobs").mkdir(exist_ok=True)
    fis = rows("FI-")
    partners: dict[str, dict] = {}
    n_files = 0
    for r in fis:
        fid, name, direction, partner, fmt, freq, loads = (r + [""] * 7)[:7]
        num = int(fid[3:])
        direction = {"in": "in", "out": "out", "both": "both"}[direction.lower()]
        pcode = slug(partner)
        kind = "mainframe" if partner.startswith("MF") or "CIF" in partner else "hub" if partner in ("PEP+", "PayPlus", "ARPS", "Titan") else "directory" if partner in ("Federal Reserve", "SWIFT", "Networks") else \
               "client" if partner == "Clients" else "enterprise" if "TIBCO" in partner else "vendor"
        partners.setdefault(pcode, {"code": pcode, "name": partner, "kind": kind, "channel": "sftp" if kind in ("client", "directory", "vendor") else "tibco" if kind in ("mainframe", "enterprise", "hub") else "local"})
        ch = partners[pcode]["channel"]
        low = fmt.lower()
        if "bai2" in low:
            layout, lkind = "bai2", None
        elif "nacha" in low:
            layout, lkind = "nacha", None
        elif any(k in low for k in ("pain", "pacs", "camt", "xml", "x9.37", "iso 20022")):
            layout, lkind = "xml-generic", None
        elif "json" in low:
            layout, lkind = "json-generic", None
        elif "mt9" in low:
            layout, lkind = "swift-mt", None
        elif "ebcdic" in low:
            layout, lkind = f"{fid}-ebcdic", "ebcdic"
        elif "csv" in low or "profile" in low or "configurable" in low and False:
            layout, lkind = f"{fid}-csv", "delimited"
        else:
            layout, lkind = f"{fid}-fixed", "fixed"
        if lkind == "ebcdic":
            lay = generic_layout(layout, "ebcdic")
            lay["record_format"] = "VB" if "VB" in fmt else "FB"
            lay["kind"] = "ebcdic"
            if lay["record_format"] == "VB":
                lay["record_length"] = None
        elif lkind == "fixed":
            lay = generic_layout(layout, "fixed")
        elif lkind == "delimited":
            lay = delimited_layout(layout)
        else:
            lay = None
        if lay:
            (APP / "layouts" / f"{layout}.yaml").write_text(yaml.safe_dump(lay, sort_keys=False, width=200), encoding="utf-8")
        sched, sla = parse_schedule(freq)
        iface = {
            "id": fid, "name": name, "partner": pcode, "direction": direction, "format": fmt, "channel": ch, "layout": layout, "handler": HANDLERS.get(num, "generic"),
            "schedule": sched, "frequency_text": freq, "sla": sla or {}, "loads_into": [x.strip() for x in re.split(r",|/", loads) if x.strip()],
            "file_pattern": f"{fid}_{{yyyymmdd}}*", "owner_team": "Positive Pay Ops" if "ARPS" in partner else "ACH Ops" if "PEP" in partner else "Wire Ops" if partner == "PayPlus" else "FileOps",
            "reversible": num in REVERSIBLE and direction == "in", "contacts": [{"name": CONTACTS.get(next((k for k in CONTACTS if partner.startswith(k)), ""), "FileOps desk"), "role": "primary", "email": f"{pcode.lower()}@demobank.example"}],
            "pipeline": {"duplicate_check": True, "decrypt": direction == "in" and kind in ("hub", "client"), "virus_scan": kind == "client", "control_totals": "fail", "reconcile": num in BAI_FIS},
            "thresholds": {"reject_fail_count": 1000, "reject_fail_pct": 5, "reject_warn_pct": 1},
            "depends_on": [],
        }
        if direction == "out":
            iface["pipeline"].update(duplicate_check=False, decrypt=False)
            iface["ack"] = {"interface": {"FI-032": "FI-033", "FI-037": "FI-038", "FI-071": "FI-074", "FI-072": "FI-074"}.get(fid), "timeout_min": 30}
        if num == 68:
            iface["depends_on"] = ["BJ-11"]
        if num in (67, 39):
            iface["downstream"] = ["BJ-11"]
        (APP / "catalog" / f"{fid}.yaml").write_text(yaml.safe_dump(iface, sort_keys=False, width=200), encoding="utf-8")
        # sample files
        d = SEED / fid
        d.mkdir(parents=True, exist_ok=True)
        if lay and lkind:
            ext = "dat" if lkind != "delimited" else "csv"
            variants = ["good", "bad_trailer", "short_record"] + (["ebcdic_garbage"] if lkind == "ebcdic" else []) + (["bad_amount"] if lkind == "delimited" else [])
            for v in variants:
                (d / f"{fid}_{v}.{ext}").write_bytes(build_sample(lay, seed=num % 9 + 1, variant=v))
                n_files += 1
        else:
            (d / "README.txt").write_text(f"{fid} uses the built-in {layout} parser. Sample content is generated by the partner simulator (app/fileops/sim.py).\n", encoding="utf-8")
    # builtin layouts (non-field-based parsers) are described for the designer
    for code, kind in (("bai2", "bai2"), ("nacha", "nacha"), ("xml-generic", "xml"), ("json-generic", "json"), ("swift-mt", "swift")):
        (APP / "layouts" / f"{code}.yaml").write_text(yaml.safe_dump({"code": code, "kind": kind, "builtin": True, "version": 1, "records": []}, sort_keys=False), encoding="utf-8")
    # partners
    extra = {"XAA": ("XAA", "vendor", "sftp"), "HR_DIRECTORY": ("HR directory", "enterprise", "sftp")}
    for code, (nm, kd, chn) in extra.items():
        partners.setdefault(code, {"code": code, "name": nm, "kind": kd, "channel": chn})
    for p in partners.values():
        p.update(max_parallel=2, contacts=[{"name": f"{p['name']} support", "role": "primary", "email": f"{p['code'].lower()}@partner.example"}], escalation=["Operations Supervisor", "Head of Payments Ops"], maintenance=[])
    (APP / "partners.yaml").write_text("# Partner directory (FOPS-28)\n" + yaml.safe_dump({"partners": list(partners.values())}, sort_keys=False, width=200), encoding="utf-8")
    # batch jobs
    for r in rows("BJ-"):
        jid, name, sched_txt, dep = (r + [""] * 4)[:4]
        sched, _ = parse_schedule(sched_txt)
        deps = re.findall(r"(FI-\d+|BJ-\d+)", dep)
        if "All intraday" in dep:
            deps = ["FI-002", "FI-004", "FI-006"]
        if "Those loads" in dep:
            deps = ["FI-001", "FI-003", "FI-005"]
        if jid == "BJ-07":
            deps = ["FI-017", "FI-001"]
        job = {"id": jid, "name": name, "schedule": sched, "schedule_text": sched_txt, "depends_on": deps, "handler": f"job.{jid.lower().replace('-', '_')}", "calendar": "bank"}
        (APP / "jobs" / f"{jid}.yaml").write_text(yaml.safe_dump(job, sort_keys=False, width=200), encoding="utf-8")
    # BJ-11 must finish before FI-068 and after FI-067/FI-039; BJ-22 after loads
    print(f"{len(fis)} interfaces, {len(partners)} partners, {n_files} sample files, {len(rows('BJ-'))} jobs; checksum {hashlib.md5(SPEC.read_bytes()).hexdigest()[:8]}")
    _ = date


if __name__ == "__main__":
    main()
