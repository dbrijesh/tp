"""Addendum v2.2 section 2 and 3: writes FI-127..FI-142 (interface + layout + sample file), new partners, and edits existing interfaces. Safe to rerun."""
from __future__ import annotations

import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
CAT = ROOT / "app" / "fileops" / "catalog"
LAY = ROOT / "app" / "fileops" / "layouts"
PARTNERS = ROOT / "app" / "fileops" / "partners.yaml"
SEED = ROOT / "seed" / "files" / "fileops"

NEW_PARTNERS = [("PEP_PLUS", "PEP+ (ACH engine)", "ACH operations"), ("AA", "Account Analysis", "Account analysis team"), ("DIAMOND", "Diamond", "Diamond support"),
                ("EDI_TRANSLATOR", "EDI translator", "EDI support"), ("IAM_SECURITY", "Security and IAM", "Security operations"), ("SMS_ARP", "SMS/ARP", "Positive pay operations")]
D1 = {"kind": "daily", "business_days_only": True}
# number, name, partner, direction, host file name, format, frequency text, schedule, loads_into, owner, handler
N = [
    (127, "ACH authorization data from PEP+ (full + delta)", "PEP_PLUS", "in", "ACHAUTH", "Fixed width", "Full nightly 01:00; delta every 2 h", {"kind": "daily", "times": ["01:00"], "business_days_only": False}, ["ach_auth_rule"], "ACH Ops", "ach_auth_in"),
    (128, "ACH review/post items for ACH positive pay", "PEP_PLUS", "in", "ACHREVPOST", "Fixed width", "Business days 07:00 and 12:00", {**D1, "times": ["07:00", "12:00"]}, ["pp_exception (kind = ach_review)"], "Positive Pay Ops", "ach_review_in"),
    (129, "PEP+ standard-format ACH activity", "PEP_PLUS", "in", "ACHSTD", "PEP+ standard format (fixed width)", "After each settlement window", {**D1, "times": ["10:30", "14:30", "17:30"]}, ["ach_entry", "transaction enrichment"], "ACH Ops", "generic"),
    (130, "ACH authorization exception decisions", "PEP_PLUS", "out", "ACHAUTHDEC", "Fixed width", "14:05 batch + intraday trickle", {**D1, "times": ["14:05"]}, ["pp_exception (kind = ach_auth)"], "Positive Pay Ops", "ach_auth_decisions_out"),
    (131, "PEP+ special reports", "PEP_PLUS", "in", "SPECIAL_PEP", "Print-image text / PDF / CSV", "Per report schedule", {**D1, "times": ["06:00"]}, ["special_report"], "Report Ops", "special_report_in"),
    (132, "ACH special reports (returns, NOC, settlement, exposure, originator)", "PEP_PLUS", "in", "SPECIAL_ACH", "Print-image text / CSV", "Daily and per window", {**D1, "times": ["06:15", "16:00"]}, ["special_report"], "Report Ops", "special_report_in"),
    (133, "EDI reports (820 remittance, 822 account analysis, translation reports)", "EDI_TRANSLATOR", "in", "SPECIAL_EDI", "X12 + print-image text", "Daily / on arrival", {**D1, "times": ["06:30"]}, ["special_report", "remittance_detail"], "Report Ops", "special_report_in"),
    (134, "Account analysis statements", "AA", "in", "AASTMT", "Print-image text / PDF + data", "Monthly BD3", {"kind": "monthly", "times": ["07:00"], "day": 3, "business_days_only": True}, ["special_report", "fee statement"], "Report Ops", "special_report_in"),
    (135, "Miscellaneous special reports", "TIBCO", "in", "SPECIAL_MISC", "Print-image text / PDF / CSV", "Per schedule", {**D1, "times": ["06:45"]}, ["special_report"], "Report Ops", "special_report_in"),
    (136, "Positive pay final disposition", "SMS_ARP", "in", "PPFINDISP", "Fixed width", "Business days 15:00", {**D1, "times": ["15:00"]}, ["pp_exception (final status)", "check status"], "Positive Pay Ops", "pp_final_in"),
    (137, "Billing service file to Account Analysis", "AA", "out", "BOFCBILLSVC2", "Fixed width", "Daily 22:00 + month-end", {"kind": "daily", "times": ["22:00"], "business_days_only": False}, ["product_enrollment", "cos_assignment", "fee_code"], "Billing Ops", "billing_service_out"),
    (138, "Billing count (volume) file to Account Analysis", "AA", "out", "BOFCBILLCNT", "Fixed width", "Daily 22:30; month-end final", {"kind": "daily", "times": ["22:30"], "business_days_only": False}, ["usage counts per company, account and fee code"], "Billing Ops", "billing_count_out"),
    (139, "Diamond outbound", "DIAMOND", "out", "DIAMOND_OUT", "Configurable (default fixed width)", "Configurable", {**D1, "times": ["20:00"]}, ["configurable query"], "FileOps", "configurable_out"),
    (140, "State of user extract (full snapshot)", "IAM_SECURITY", "out", "USERSTATE", "CSV or fixed width", "Daily 02:00", {"kind": "daily", "times": ["02:00"], "business_days_only": False}, ["user", "grant", "mfa_factor", "session", "login_event"], "Security Ops", "user_state_out"),
    (141, "IMMA prior-day BAI2", "MF", "in", "IMMA_PRIOR", "BAI2", "Business days 05:15", {**D1, "times": ["05:15"]}, ["balance_snapshot", "transaction"], "Mainframe Ops", "bai2_balances"),
    (142, "IMMA current-day BAI2", "MF", "in", "IMMA_CURRENT", "BAI2", "Hourly 08:00-17:00", {**D1, "kind": "intraday", "window": ["08:00", "17:00"], "interval_min": 60}, ["balance_snapshot", "transaction"], "Mainframe Ops", "bai2_balances"),
]
EDITS = {  # existing interface -> changes (addendum section 3)
    "FI-039": {"name": "ACH authorization exceptions (unauthorised debits blocked by filter rules)", "notes": "Decisions now go on FI-130"},
    "FI-040": {"name": "ACH positive pay review decisions", "notes": "Source items are FI-128"},
    "FI-067": {"partner": "SMS_ARP", "host_file_name": "PPEXC02", "channel": "tibco"},
    "FI-068": {"partner": "SMS_ARP", "host_file_name": "ISO2", "channel": "tibco", "notes": "Outbound decision file"},
    "FI-069": {"partner": "SMS_ARP", "host_file_name": "PPDEC02", "channel": "tibco", "notes": "Decisions recorded on the host: defaults applied plus decisions entered by bank ops or branches"},
    "FI-050": {"host_file_configurable": True, "refresh": "Weekly full plus daily delta", "flag_disappeared": "routing"},
    "FI-059": {"host_file_configurable": True, "refresh": "Weekly full plus daily delta", "flag_disappeared": "routing"},
    "FI-060": {"refresh": "Monthly full plus weekly delta", "flag_disappeared": "bic"},
    "FI-018": {"linked_to": "FI-134"},
    "FI-110": {"notes": "Change events. Daily full snapshot is FI-140"},
    "FI-109": {"notes": "Real-time billing event stream. Batch billing to Account Analysis uses FI-137 and FI-138"},
    **{f"FI-{n:03d}": {"account_type_routing": True} for n in range(1, 8)},
}


def layout(code: str) -> dict:
    hdr = {"code": "H", "name": "Header", "match_start": 0, "match_value": "H", "match_len": 1, "length": 80, "fields": [
        {"name": "rec", "start": 0, "length": 1}, {"name": "file_date", "start": 1, "length": 8, "type": "date", "date_format": "CCYYMMDD", "required": True},
        {"name": "interface", "start": 9, "length": 8}, {"name": "seq", "start": 17, "length": 4, "type": "numeric"}, {"name": "test", "start": 21, "length": 1}]}
    det = {"code": "D", "name": "Detail", "match_start": 0, "match_value": "D", "match_len": 1, "length": 80, "fields": [
        {"name": "rec", "start": 0, "length": 1}, {"name": "key", "start": 1, "length": 12, "required": True, "target": "reference"},
        {"name": "account", "start": 13, "length": 12, "required": True, "target": "account_number"},
        {"name": "value_date", "start": 25, "length": 8, "type": "date", "date_format": "CCYYMMDD", "required": True},
        {"name": "amount", "start": 33, "length": 15, "type": "numeric", "scale": 2, "required": True, "target": "amount"},
        {"name": "status", "start": 48, "length": 2}, {"name": "description", "start": 50, "length": 30, "target": "description"}]}
    trl = {"code": "T", "name": "Trailer", "match_start": 0, "match_value": "T", "match_len": 1, "length": 80, "fields": [
        {"name": "rec", "start": 0, "length": 1}, {"name": "count", "start": 1, "length": 8, "type": "numeric"}, {"name": "total", "start": 9, "length": 15, "type": "numeric", "scale": 2}]}
    return {"code": code, "kind": "fixed", "encoding": "ascii", "record_format": "LF", "record_length": 80, "version": 1,
            "trailer": {"record": "T", "count_field": "count", "amount_field": "total", "amount_source": "amount"}, "records": [hdr, det, trl]}


def sample(fid: str, n: int = 3, bad: bool = False) -> str:
    lines = [f"H20261105{fid:<8}0001"]
    tot = 0
    for i in range(1, n + 1):
        amt = 10000 * i
        tot += amt
        lines.append(f"D{fid[3:]}{i:09d}".ljust(13) + f"ACCT{i:08d}".ljust(12) + "20261105" + f"{amt:015d}" + "OK" + f"Sample item {i}".ljust(30))
    lines.append(f"T{n:08d}{tot + (1 if bad else 0):015d}")
    return "\n".join(x.ljust(80) for x in lines) + "\n"


def main() -> None:
    doc = yaml.safe_load(PARTNERS.read_text(encoding="utf-8"))
    ps = doc["partners"]
    have = {p["code"] for p in ps}
    for code, name, team in NEW_PARTNERS:
        if code not in have:
            ps.append({"code": code, "name": name, "kind": "enterprise", "channel": "tibco", "max_parallel": 2, "contacts": [{"name": team, "role": "primary", "email": f"{code.lower()}@partner.example"}],
                       "escalation": ["Operations Supervisor", "Head of Payments Ops"], "maintenance": []})
    PARTNERS.write_text("# Partner directory (FOPS-28)\n" +yaml.safe_dump(doc, sort_keys=False, allow_unicode=True), encoding="utf-8")
    bai_layout = "bai2"
    for num, name, partner, direction, host, fmt, freq, sched, loads, owner, handler in N:
        fid = f"FI-{num}"
        bai = handler == "bai2_balances"
        lay = bai_layout if bai else f"{fid}-fixed"
        iface = {"id": fid, "name": name, "partner": partner, "direction": direction, "format": fmt, "channel": "tibco", "layout": lay, "handler": handler, "host_file_name": host,
                 "host_file_configurable": True, "schedule": sched, "frequency_text": freq, "sla": {"latest": "09:00"} if direction == "in" else {}, "loads_into": loads,
                 "file_pattern": f"{host}_{{yyyymmdd}}*", "owner_team": owner, "reversible": direction == "in" and handler != "special_report_in",
                 "contacts": [{"name": owner, "role": "primary", "email": f"{partner.lower()}@demobank.example"}],
                 "pipeline": {"duplicate_check": direction == "in", "decrypt": direction == "in", "virus_scan": False, "control_totals": "fail", "reconcile": False},
                 "thresholds": {"reject_fail_count": 1000, "reject_fail_pct": 5, "reject_warn_pct": 1}, "depends_on": [], "downstream": []}
        (CAT / f"{fid}.yaml").write_text(yaml.safe_dump(iface, sort_keys=False), encoding="utf-8")
        if not bai:
            (LAY / f"{lay}.yaml").write_text(yaml.safe_dump(layout(lay), sort_keys=False), encoding="utf-8")
            if direction == "in":
                d = SEED / fid
                d.mkdir(parents=True, exist_ok=True)
                (d / f"{fid}_good.dat").write_text(sample(fid), encoding="utf-8")
                (d / f"{fid}_bad_trailer.dat").write_text(sample(fid, bad=True), encoding="utf-8")
    for fid, ch in EDITS.items():
        p = CAT / f"{fid}.yaml"
        if not p.exists():
            print("missing", fid)
            continue
        d = yaml.safe_load(p.read_text(encoding="utf-8"))
        d.update(ch)
        p.write_text(yaml.safe_dump(d, sort_keys=False), encoding="utf-8")
    print("done", len(N), "interfaces,", len(EDITS), "edits")


if __name__ == "__main__":
    sys.exit(main())
