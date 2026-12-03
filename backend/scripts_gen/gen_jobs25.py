"""Writes BJ-23..26 and PJ-01..18 job definitions, the retention settings, and removes BJ-14 (replaced by the PJ family)."""
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from app.fileops import purge  # noqa: E402

J = ROOT / "app" / "fileops" / "jobs"
BJ = [
    ("BJ-23", "Secure message housekeeping", {"kind": "daily", "times": ["01:30"], "business_days_only": False}, "Daily 01:30", []),
    ("BJ-24", "Scheduled alert evaluation", {"kind": "daily", "times": ["06:00"], "business_days_only": False, "after": ["FI-001", "FI-002", "FI-003", "FI-004", "FI-005", "FI-006", "FI-007", "FI-141", "FI-142"]}, "After balance loads; daily 06:00", ["FI-001"]),
    ("BJ-25", "Future-dated payment warehouse release", {"kind": "daily", "times": ["00:30", "06:30", "11:30"], "business_days_only": True}, "Business days 00:30 and before each rail window", ["BJ-05"]),
    ("BJ-26", "Billing extract build for FI-137 and FI-138", {"kind": "daily", "times": ["21:45"], "business_days_only": False}, "Daily 21:45; month-end final", []),
]
for code, name, sched, text, dep in BJ:
    (J / f"{code}.yaml").write_text(yaml.safe_dump({"id": code, "name": name, "schedule": sched, "schedule_text": text, "depends_on": dep, "handler": f"job.{code.lower().replace('-', '_')}", "calendar": "bank"}, sort_keys=False), encoding="utf-8")
for i, (code, job) in enumerate(purge.JOBS.items()):
    mm = (i * 5) % 60
    (J / f"{code}.yaml").write_text(yaml.safe_dump({"id": code, "name": f"Purge: {job.name}", "kind": "purge", "schedule": {"kind": "weekly", "weekday": "sun", "times": [f"03:{mm:02d}"], "business_days_only": False},
                                                    "schedule_text": f"Weekly Sun 03:{mm:02d}", "depends_on": [], "handler": f"job.{code.lower().replace('-', '_')}", "calendar": "bank", "notes": job.note}, sort_keys=False), encoding="utf-8")
(J / "BJ-14.yaml").unlink(missing_ok=True)
pf = ROOT / "app" / "sam" / "params.yaml"
txt = pf.read_text(encoding="utf-8")
add = ""
for code, job in purge.JOBS.items():
    k = purge.key(code)
    if k in txt:
        continue
    mx = 36500
    add += f"- key: {k}\n  type: int\n  default: {job.days}\n  min: 0\n  max: {mx}\n  description: How many days {job.name.lower()} are kept before the purge job removes them. 0 means never purge.\n  owner: Compliance\n  restart: false\n"
for k, d, desc in (("retention.pj_04_outbox_days", 30, "How many days the development outbox is kept."), ("messaging.autoclose_days", 7, "How many days a resolved conversation waits before it closes by itself.")):
    if k not in txt:
        add += f"- key: {k}\n  type: int\n  default: {d}\n  min: 1\n  max: 3650\n  description: {desc}\n  owner: Operations\n  restart: false\n"
pf.write_text(txt.rstrip("\n") + "\n" + add, encoding="utf-8")
print("jobs written; params added:", add.count("- key:"))
