"""Test-file mode (FOPS-32..34). A file is a test when it says so (a test flag in the header, a TEST_ file-name prefix) or when a person marks it as one on upload. Test files run the whole pipeline
in sandbox mode: parse, check, control totals and a results report, but nothing is loaded and nothing goes on to PEP+ or PayPlus. The results go back to the sender (FOPS-33)."""
from __future__ import annotations

import re
from pathlib import Path

from app.fileops import channels

TEST_PREFIX = re.compile(r"^(TEST[_.-])", re.IGNORECASE)


def detect(iface: dict, name: str, data: bytes) -> str | None:
    """The reason this file is a test, or None. `test_indicator` on the interface sets where a header flag is: {record: 'H', start: 21, value: 'T'}.
    NACHA files carry the flag in the file header's file ID modifier position, so FI-032..034 default to checking that."""
    if TEST_PREFIX.match(Path(name).name):
        return "file name starts with TEST_"
    ind = iface.get("test_indicator")
    if ind is None and iface.get("format", "").lower().startswith(("fixed", "pep+")):
        ind = {"record": "H", "start": 21, "value": "T"}  # the generic header written by the sample layouts
    if not ind:
        return None
    try:
        first = data[:400].decode("ascii", "ignore").splitlines()[0]
    except IndexError:
        return None
    if first[:1] == ind["record"] and first[ind["start"]:ind["start"] + len(ind["value"])] == ind["value"]:
        return "test flag in the file header"
    return None


def results_report(iface: dict, run_name: str, counts: dict, rejects: list[dict], reason: str, status: str, error: str | None = None) -> dict:
    """The accepted and rejected records with reasons, as shown on the sender's File Services screen. Rejected rows are capped at 200; the count is always complete."""
    return {"interface": iface["id"], "file": run_name, "test": True, "reason": reason, "status": status, "read": counts.get("read", 0), "accepted": counts.get("valid", 0),
            "rejected": counts.get("rejected", 0), "rejects": [{"record": r["record_no"], "field": r.get("field"), "error": r["error"]} for r in rejects[:200]],
            "message": ("Test passed. Nothing was loaded." if status.startswith("Completed") and not counts.get("rejected") else
                        "Test finished with problems. Fix the records listed and send the file again." if status.startswith("Completed") else f"Test failed: {error or 'the file could not be read'} Nothing was loaded.")}


def response_text(rep: dict) -> str:
    """A plain response file for host-to-host senders (FI-124 style): one header, one line per rejected record, one trailer."""
    lines = [f"H{rep['interface']:<8}{'TEST':<6}{rep['status'][:20]:<20}{rep['file'][:40]:<40}"]
    lines += [f"R{r['record']:08d} {str(r.get('field') or ''):<16}{r['error'][:60]}" for r in rep["rejects"]]
    lines.append(f"T{rep['read']:08d}{rep['accepted']:08d}{rep['rejected']:08d}")
    return "\n".join(lines) + "\n"


def write_response(rep: dict, run_id: str) -> Path:
    d = channels.root() / "responses"
    d.mkdir(parents=True, exist_ok=True)
    p = d / f"TESTRESP_{rep['interface']}_{run_id[:8]}.txt"
    p.write_text(response_text(rep), encoding="utf-8")
    return p
