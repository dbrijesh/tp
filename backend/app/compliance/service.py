"""Audit and compliance by design (SPEC_BANK_ADMIN 7.3): the control library, evidence collectors, continuous control tests, daily seals and the evidence pack builder."""
from __future__ import annotations

import csv
import hashlib
import io
import json
import zipfile
from datetime import timedelta
from functools import lru_cache
from pathlib import Path

import yaml
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import audit
from app.core.errors import AppError
from app.core.types import utcnow
from app.events import chain
from app.formats.pdf import signature
from app.models.bank_admin import ConfigObject, ConfigVersion
from app.models.ent2 import SodViolation
from app.models.gov33 import ConfigEvent, FlagEvent, RetentionHold, RetentionRun
from app.models.gov34 import ChangeRisk, ControlException, ControlTestResult, EvidencePack
from app.models.identity import User
from app.models.ops30 import OpsIncident
from app.models.platform import AuditEvent, EntitlementReview
from app.models.session_intel import SessionAction

HERE = Path(__file__).resolve().parent
DATA = Path(__file__).resolve().parents[2] / "data"
PACK_DIR = DATA / "evidence"
SEAL_DIR = DATA / "fileops" / "audit_seals"
HIGH_RISK = {"policy", "retention", "param", "price_plan", "flag"}
CAP = 2000


@lru_cache(maxsize=1)
def controls() -> dict[str, dict]:
    rows = yaml.safe_load((HERE / "controls.yaml").read_text(encoding="utf-8"))["controls"]
    ids = [c["id"] for c in rows]
    if len(ids) != len(set(ids)):
        raise RuntimeError("controls.yaml has a duplicate control")
    for c in rows:
        for e in c["evidence"]:
            if e not in COLLECTORS:
                raise RuntimeError(f"{c['id']} names unknown evidence '{e}'")
        for t in c["tests"]:
            if t not in TESTS:
                raise RuntimeError(f"{c['id']} names unknown test '{t}'")
    return {c["id"]: c for c in rows}


# ---- evidence collectors: each returns a title, columns and rows for a period ----------------------------------------------
def _d(x) -> str:  # noqa: ANN001
    return x.isoformat(timespec="seconds") if x else ""


async def _access_reviews(s, a, b):  # noqa: ANN001
    rows = (await s.scalars(select(EntitlementReview).where(EntitlementReview.created_at >= a, EntitlementReview.created_at <= b))).all()
    return "Access reviews", ["title", "status", "due", "completed"], [[r.title, r.status, r.due_date, _d(r.completed_at)] for r in rows]


async def _sod(s, a, b):  # noqa: ANN001
    rows = (await s.scalars(select(SodViolation).where(SodViolation.created_at <= b))).all()
    return "Separation of duties violations", ["rule", "severity", "status", "justification"], [[r.rule_code, r.severity, r.status, r.justification or ""] for r in rows]


async def _changes(s, a, b):  # noqa: ANN001
    out = []
    for v, o in (await s.execute(select(ConfigVersion, ConfigObject).join(ConfigObject, ConfigObject.id == ConfigVersion.object_id).where(ConfigVersion.created_at >= a, ConfigVersion.created_at <= b))).all():
        out.append([o.kind, o.key, v.n, v.state, v.maker_id or "", len(v.checkers_json or []), "yes" if v.maker_id and all(c.get("user_id") != v.maker_id for c in v.checkers_json or []) else "no"])
    return "Configuration changes with approvals", ["kind", "key", "version", "state", "maker", "checkers", "maker differs from checkers"], out


async def _flags(s, a, b):  # noqa: ANN001
    rows = (await s.scalars(select(FlagEvent).where(FlagEvent.at >= a, FlagEvent.at <= b))).all()
    return "Feature flag changes", ["when", "flag", "action", "reason"], [[_d(r.at), r.key, r.action, r.reason or ""] for r in rows]


async def _retention(s, a, b):  # noqa: ANN001
    rows = (await s.scalars(select(RetentionRun).where(RetentionRun.mode == "real", RetentionRun.created_at >= a, RetentionRun.created_at <= b))).all()
    return "Retention runs and certificates", ["run", "finished", "records", "keys hash", "signature"], [[r.id, _d(r.finished_at), r.total, r.keys_hash or "", r.signature or ""] for r in rows]


async def _incidents(s, a, b):  # noqa: ANN001
    rows = (await s.scalars(select(OpsIncident).where(OpsIncident.created_at >= a, OpsIncident.created_at <= b))).all()
    return "Incidents", ["title", "component", "status", "probable cause"], [[r.title, r.component, r.status, r.probable_cause] for r in rows]


async def _sessions(s, a, b):  # noqa: ANN001
    rows = (await s.scalars(select(SessionAction).where(SessionAction.at >= a, SessionAction.at <= b))).all()
    return "Session terminations and restrictions", ["when", "action", "trigger"], [[_d(r.at), r.action, r.trigger] for r in rows]


async def _holds(s, a, b):  # noqa: ANN001
    rows = (await s.scalars(select(ChangeRisk).where(ChangeRisk.occurred_at >= a, ChangeRisk.occurred_at <= b))).all()
    return "Admin change risk holds", ["when", "change", "score", "band", "rule", "status"], [[_d(r.occurred_at), r.change_type, r.score, r.band, r.rule_key or "", r.status] for r in rows if r.band in ("high", "critical")]


async def _extract(s, a, b):  # noqa: ANN001
    rows = (await s.scalars(select(AuditEvent).where(AuditEvent.occurred_at >= a, AuditEvent.occurred_at <= b).order_by(AuditEvent.seq).limit(CAP))).all()
    return f"Audit extract (first {CAP})", ["seq", "when", "actor type", "action", "object", "outcome", "reason", "hash"], [[r.seq, _d(r.occurred_at), r.actor_type, r.action, f"{r.object_type or ''}:{r.object_id or ''}", r.outcome, r.reason or "", r.hash] for r in rows]


async def _chain(s, a, b):  # noqa: ANN001
    v = await chain.verify(s)
    seals = await chain.verify_seals(s)
    return "Audit chain verification", ["check", "result", "detail"], [["Entry chain", "valid" if v.get("valid") else "BROKEN", f"{v.get('checked', 0)} entries checked" + (f"; first bad entry {v['broken_at_seq']}" if v.get("broken_at_seq") else "")], ["Seals", "valid" if seals.get("valid") else "BROKEN", f"{seals.get('checked', 0)} seals"]]


COLLECTORS = {"access_reviews": _access_reviews, "sod_violations": _sod, "change_sets": _changes, "flag_changes": _flags, "retention_certs": _retention, "incidents": _incidents, "session_terminations": _sessions,
              "change_risk_holds": _holds, "audit_extract": _extract, "audit_chain": _chain}


# ---- continuous control tests (SAM-337) ------------------------------------------------------------------------------------
async def _t_orphans(s):  # noqa: ANN001
    n = len((await s.scalars(select(User.id).where(User.user_type == "bank", User.status == "active", User.staff_role.is_(None)))).all())
    return n == 0, f"{n} active staff accounts have no role"


async def _t_checkers(s):  # noqa: ANN001
    bad = []
    for v, o in (await s.execute(select(ConfigVersion, ConfigObject).join(ConfigObject, ConfigObject.id == ConfigVersion.object_id).where(ConfigVersion.state.in_(("active", "superseded"))))).all():
        if o.kind in HIGH_RISK and v.n > 0 and v.maker_id and (not v.checkers_json or any(c.get("user_id") == v.maker_id for c in v.checkers_json)):
            bad.append(f"{o.kind}:{o.key} v{v.n}")
    return not bad, (f"{len(bad)} high-risk versions without a different checker: " + ", ".join(bad[:5])) if bad else "Every high-risk version had a checker who was not its maker"


async def _t_chain(s):  # noqa: ANN001
    v = await chain.verify(s)
    return bool(v.get("valid")), f"{v.get('checked', 0)} entries checked" + ("" if v.get("valid") else f"; first bad entry {v.get('broken_at_seq')}")


async def _t_sod(s):  # noqa: ANN001
    n = len((await s.scalars(select(SodViolation.id).where(SodViolation.status == "open", SodViolation.severity == "block"))).all())
    return n == 0, f"{n} open blocking separation of duties violations"


async def _t_holds(s):  # noqa: ANN001
    today = utcnow().date().isoformat()
    late = [h.id for h in (await s.scalars(select(RetentionHold).where(RetentionHold.status == "active", RetentionHold.review_date < today))).all()]
    return not late, f"{len(late)} legal holds are past their review date"


TESTS = {"no_orphaned_staff": _t_orphans, "high_risk_two_checkers": _t_checkers, "chain_verifies": _t_chain, "sod_open_blockers": _t_sod, "holds_reviewed": _t_holds}


async def run_tests(s: AsyncSession, ctx=None) -> list[dict]:  # noqa: ANN001
    """SAM-337: run every control test. A failure opens a control exception (one open at a time per test); a pass closes it."""
    out = []
    for key, fn in TESTS.items():
        ok, detail = await fn(s)
        ids = sorted(c["id"] for c in controls().values() if key in c["tests"])
        s.add(ControlTestResult(test_key=key, control_ids_json=ids, passed=ok, detail=detail[:400]))
        open_ = await s.scalar(select(ControlException).where(ControlException.test_key == key, ControlException.status == "open"))
        if not ok and open_ is None:
            s.add(ControlException(test_key=key, detail=detail[:400]))
            await audit(s, ctx, "audit.control_failed", "control_test", key, after={"controls": ids}, reason=detail[:200], actor_type=None if ctx else "system")
        elif ok and open_ is not None:
            open_.status, open_.resolved_at, open_.note = "resolved", utcnow(), "The test passed again."
        out.append({"test": key, "passed": ok, "detail": detail, "controls": ids})
    return out


# ---- daily seal (SAM-331) --------------------------------------------------------------------------------------------------
async def daily_seal(s: AsyncSession, ctx=None) -> dict:  # noqa: ANN001
    row = await chain.seal(s, getattr(ctx, "user_id", None))
    if row is None:
        return {"sealed": False, "reason": "Nothing new to seal"}
    SEAL_DIR.mkdir(parents=True, exist_ok=True)
    f = SEAL_DIR / f"seal-{row.to_seq}.json"  # the export folder stands in for write-once storage
    f.write_text(json.dumps({"from_seq": row.from_seq, "to_seq": row.to_seq, "entries": row.entries, "root_hash": row.root_hash, "prev_seal_hash": row.prev_seal_hash, "seal_hash": row.seal_hash,
                             "sealed_at": utcnow().isoformat(timespec="seconds")}, indent=2), encoding="utf-8")
    return {"sealed": True, "to_seq": row.to_seq, "entries": row.entries, "file": f.name}


# ---- evidence packs (SAM-335) ----------------------------------------------------------------------------------------------
def narrative(cid: str, ctl: dict, sections: dict[str, tuple[str, list, list]], tests: list[dict]) -> str:
    """A short plain-language note per control, written only from the numbers in the evidence. The auditor reviews it."""
    parts = [f"{cid}: {ctl['title']}."]
    for e in ctl["evidence"]:
        title, cols, rows = sections[e]
        parts.append(f"{title}: {len(rows)} record{'s' if len(rows) != 1 else ''} in the period.")
    for t in tests:
        if t["test"] in ctl["tests"]:
            parts.append(f"Check '{t['test'].replace('_', ' ')}': {'passed' if t['passed'] else 'FAILED'} ({t['detail']}).")
    return " ".join(parts)


def _csv(cols: list, rows: list) -> bytes:
    b = io.StringIO()
    w = csv.writer(b)
    w.writerow(cols)
    w.writerows(rows)
    return b.getvalue().encode("utf-8")


async def build_pack(s: AsyncSession, ctx, framework: str, control_ids: list[str] | None, d_from: str, d_to: str, scope: str | None = None) -> EvidencePack:  # noqa: ANN001
    if framework not in ("ffiec", "soc2"):
        raise AppError("VALIDATION_ERROR", "Choose ffiec or soc2.")
    chosen = [c for c in controls().values() if c["framework"] == framework and (not control_ids or c["id"] in control_ids)]
    if not chosen:
        raise AppError("VALIDATION_ERROR", "Choose at least one control from that framework.")
    try:
        a = __import__("datetime").datetime.fromisoformat(d_from + "T00:00:00+00:00")
        b = __import__("datetime").datetime.fromisoformat(d_to + "T23:59:59+00:00")
    except ValueError as e:
        raise AppError("VALIDATION_ERROR", "Write the period as dates like 2026-01-01.") from e
    if b < a:
        raise AppError("VALIDATION_ERROR", "The period ends before it starts.")
    needed = sorted({e for c in chosen for e in c["evidence"]} | {"audit_chain"})
    sections = {k: await COLLECTORS[k](s, a, b) for k in needed}
    tests = await run_tests(s, ctx)
    files: dict[str, bytes] = {}
    for k, (title, cols, rows) in sections.items():
        files[f"evidence/{k}.csv"] = _csv(cols, rows)
    notes = {c["id"]: narrative(c["id"], c, sections, tests) for c in chosen}
    index = [["control", "area", "title", "evidence files", "checks", "narrative"]] + [[c["id"], c["area"], c["title"], "; ".join(f"evidence/{e}.csv" for e in c["evidence"]), ", ".join(c["tests"]), notes[c["id"]]] for c in chosen]
    files["control_index.csv"] = _csv(index[0], index[1:])
    _, ccols, crows = sections["audit_chain"]
    chain_ok = all(r[1] == "valid" for r in crows)
    pack = EvidencePack(framework=framework, controls_json=[c["id"] for c in chosen], period_from=d_from, period_to=d_to, scope=scope, chain_valid=chain_ok, built_by=ctx.user_id)
    s.add(pack)
    await s.flush()
    files["cover.txt"] = (f"Evidence pack {pack.id}\nFramework: {framework.upper()}\nPeriod: {d_from} to {d_to}\nScope: {scope or 'whole bank'}\nBuilt: {utcnow().isoformat(timespec='seconds')}\n"
                          f"Audit chain: {'valid' if chain_ok else 'BROKEN'}\nControls: {len(chosen)}\n").encode()
    manifest = {name: hashlib.sha256(data).hexdigest() for name, data in sorted(files.items())}
    mj = json.dumps({"pack": pack.id, "files": manifest}, indent=2, sort_keys=True).encode()
    files["manifest.json"] = mj
    pack.manifest_hash = hashlib.sha256(mj).hexdigest()
    pack.files = len(files)
    pack.chain_checked = 1
    files["manifest.sig"] = signature(f"{pack.id}|{pack.manifest_hash}").encode()
    PACK_DIR.mkdir(parents=True, exist_ok=True)
    pack.file_key = f"evidence/{pack.id}.zip"
    with zipfile.ZipFile(DATA / pack.file_key, "w", zipfile.ZIP_DEFLATED) as z:
        for name, data in files.items():
            z.writestr(name, data)
    await audit(s, ctx, "audit.evidence_pack_built", "evidence_pack", pack.id, after={"framework": framework, "controls": len(chosen), "files": len(files), "chain_valid": chain_ok}, reason=f"Evidence pack for {d_from} to {d_to}")
    return pack


def verify_pack(path: Path) -> dict:
    """Recompute every file hash against the manifest, and the manifest against its signature."""
    with zipfile.ZipFile(path) as z:
        names = set(z.namelist())
        man = json.loads(z.read("manifest.json"))
        bad = [n for n, h in man["files"].items() if n not in names or hashlib.sha256(z.read(n)).hexdigest() != h]
        mh = hashlib.sha256(z.read("manifest.json")).hexdigest()
        sig_ok = z.read("manifest.sig").decode() == signature(f"{man['pack']}|{mh}")
    return {"ok": not bad and sig_ok, "bad_files": bad, "signature_ok": sig_ok, "files": len(man["files"])}


def audit_window(days: int = 90) -> tuple[str, str]:
    return (utcnow() - timedelta(days=days)).date().isoformat(), utcnow().date().isoformat()


__all__ = ["ConfigEvent"]
