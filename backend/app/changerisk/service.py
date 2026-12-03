"""Admin change risk (SPEC_BANK_ADMIN 7.2). Every admin change is scored by the `admin_change` scorer; sequence rules watch each company's recent changes; a critical band or a matching
sequence holds the change and the payments it could enable, opens a callback task, and alerts the company's administrators. The fraud module link (FI-163) is a JSON lines file."""
from __future__ import annotations

import json
from datetime import timedelta
from decimal import Decimal
from fnmatch import fnmatchcase
from functools import lru_cache
from pathlib import Path
from zoneinfo import ZoneInfo

import yaml
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import audit
from app.core.errors import AppError
from app.core.types import utcnow
from app.entitlements import service as ents
from app.models.gov34 import CallbackTask, ChangeRisk, FraudSignal
from app.models.identity import Company, LoginEvent, User
from app.models.policy31 import FraudLock
from app.policy import configcore
from app.risk import port as risk

HERE = Path(__file__).resolve().parent
KIND_BANDS = "risk_bands"
configcore.register_schema(KIND_BANDS, {"medium": int, "high": int, "critical": int})
BAND_ORDER = ("low", "medium", "high", "critical")
FRICTION = {"low": "none", "medium": "step_up", "high": "second_admin", "critical": "hold_callback"}
HOLD_DAYS = 7
EXCHANGE_DIR = Path(__file__).resolve().parents[2] / "data" / "fileops" / "FI-163" / "out"


@lru_cache(maxsize=1)
def types() -> dict:
    return yaml.safe_load((HERE / "changetypes.yaml").read_text(encoding="utf-8"))


# ---- sequence rules -----------------------------------------------------------------------------------------------
def match_rule(rule: dict, history: list[tuple[str, float]]) -> bool:
    """`history` is [(change_type, hours_ago)], oldest first, with the newest change last. A rule fires when that newest change completes it."""
    if not history:
        return False
    now_t = history[-1][0]
    win = [(t, h) for t, h in history if h <= rule["window_hours"]]
    if rule["kind"] == "count":
        n = sum(1 for t, _ in win if t == rule["type"])
        if now_t != rule["type"] or n < rule["count"]:
            return False
        qb = rule.get("quiet_baseline")
        if qb:
            before = sum(1 for t, h in history if t == qb["type"] and h <= qb["days"] * 24 and h > rule["window_hours"])
            if before > qb["max"]:
                return False
        return True
    steps = rule["steps"]
    if now_t not in steps[-1]:
        return False
    i = 0
    for t, _ in win[:-1]:  # in order, not counting the newest change
        if i < len(steps) - 1 and t in steps[i]:
            i += 1
    return i == len(steps) - 1


@lru_cache(maxsize=1)
def rules() -> list[dict]:
    """The seed rules. A rule whose own test cases fail is a startup error, so a bad rule never goes live."""
    out = yaml.safe_load((HERE / "sequences.yaml").read_text(encoding="utf-8"))["rules"]
    for r in out:
        for t in r.get("tests", []):
            hist = sorted([(e["type"], float(e["hours_ago"])) for e in t["events"]], key=lambda x: -x[1])
            if match_rule(r, hist) != (t["expect"] == "match"):
                raise RuntimeError(f"Sequence rule {r['key']} fails its own test '{t['name']}'.")
    return out


def run_rule_tests() -> list[dict]:
    res = []
    for r in rules():
        for t in r.get("tests", []):
            hist = sorted([(e["type"], float(e["hours_ago"])) for e in t["events"]], key=lambda x: -x[1])
            res.append({"rule": r["key"], "test": t["name"], "expected": t["expect"], "passed": match_rule(r, hist) == (t["expect"] == "match")})
    return res


# ---- scoring ------------------------------------------------------------------------------------------------------
async def bands(s: AsyncSession) -> dict:
    b = await configcore.get(s, KIND_BANDS, "admin_change")
    return b or risk.registry()["admin_change"]["bands"]


def band_for(score: int, b: dict) -> str:
    return "critical" if score >= b["critical"] else "high" if score >= b["high"] else "medium" if score >= b["medium"] else "low"


def map_event(etype: str, payload: dict | None, amount: Decimal | None = None) -> str | None:
    text = json.dumps(payload or {}, default=str).lower()
    for m in types()["map"]:
        if fnmatchcase(etype, m["pattern"]) and (not m.get("contains") or m["contains"] in text):
            ct = m["change_type"]
            if ct == "payment_release" and amount is not None and amount >= Decimal(types()["large_payment_amount"]):
                return "payment_release_large"
            return ct
    return None


async def _facts(s: AsyncSession, company_id: str | None, actor_id: str | None, change_type: str, now, extra: dict) -> dict:
    co = await s.get(Company, company_id) if company_id else None
    actor = await s.get(User, actor_id) if actor_id else None
    since = now - timedelta(hours=24)
    n24 = int(await s.scalar(select(func.count()).select_from(ChangeRisk).where(ChangeRisk.company_id == company_id, ChangeRisk.occurred_at >= since)) or 0) if company_id else 0
    local = now.astimezone(ZoneInfo("America/New_York"))
    f = {"change_type": change_type, "company_age_days": (now - co.created_at).days if co else 999, "actor_tenure_days": (now - actor.created_at).days if actor else 999,
         "business_hours": 7 <= local.hour < 19, "changes_24h": n24, "session_risk": 0, "new_device": False, "recent_recovery": False, "limit_ratio": 1}
    if actor_id:
        f["new_device"] = bool(await s.scalar(select(func.count()).select_from(LoginEvent).where(LoginEvent.user_id == actor_id, LoginEvent.new_device.is_(True), LoginEvent.at >= now - timedelta(hours=12))))
    return {**f, **{k: v for k, v in extra.items() if v is not None}}


async def _history(s: AsyncSession, company_id: str, now, hours: float) -> list[tuple[str, float]]:
    rows = (await s.scalars(select(ChangeRisk).where(ChangeRisk.company_id == company_id, ChangeRisk.occurred_at >= now - timedelta(hours=hours)).order_by(ChangeRisk.occurred_at))).all()
    return [(r.change_type, (now - r.occurred_at).total_seconds() / 3600) for r in rows]


async def observe(s: AsyncSession, ctx, company_id: str | None, actor_id: str | None, change_type: str, *, ref: str | None = None, summary: str | None = None, extra: dict | None = None, at=None) -> ChangeRisk:  # noqa: ANN001
    """Score one admin change, check the sequence rules, apply the friction for its band, and tell the fraud module. Called by the event subscriber and by modules that make admin changes."""
    now = at or utcnow()
    facts = await _facts(s, company_id, actor_id, change_type, now, extra or {})
    r = risk.score("admin_change", facts)
    b = await bands(s)
    band = band_for(r["score"], b)
    hist = await _history(s, company_id, now, 24 * 31) if company_id else []
    hist.append((change_type, 0.0))
    matched = next((x for x in rules() if match_rule(x, hist)), None)
    if matched and BAND_ORDER.index(matched["band"]) > BAND_ORDER.index(band):
        band = matched["band"]
    row = ChangeRisk(company_id=company_id, actor_id=actor_id, change_type=change_type, ref=ref, summary=(summary or types()["labels"].get(change_type, change_type))[:300], score=r["score"], band=band,
                     reasons_json=r["reasons"] + ([{"id": matched["key"], "label": matched["name"], "weight": 0}] if matched else []), friction=FRICTION[band], rule_key=matched["key"] if matched else None, occurred_at=now,
                     status={"low": "ok", "medium": "step_up", "high": "second_approval", "critical": "held"}[band])
    s.add(row)
    await s.flush()
    if await _callback_required(s, company_id, change_type) and row.status != "held":
        row.band, row.friction, row.status = "critical", "hold_callback", "held"
        row.reasons_json = [*row.reasons_json, {"id": "bank_callback_rule", "label": "The bank asked for a callback on every payee change", "weight": 0}]
    if row.status == "held":
        await _hold(s, ctx, row)
    publish(row)
    await log_out(s, row)
    return row


async def _callback_required(s: AsyncSession, company_id: str | None, change_type: str) -> bool:
    if not company_id or change_type not in ("payee_added", "payee_bank_changed"):
        return False
    co = await s.get(Company, company_id)
    c = (co.settings_json or {}).get("require_callback") if co else None
    return bool(c and str(c.get("until", "")) >= utcnow().date().isoformat())


async def _number_on_file(s: AsyncSession, company_id: str | None) -> str | None:
    u = await s.scalar(select(User).where(User.company_id == company_id, User.status == "active", User.mobile.is_not(None)).order_by(User.created_at)) if company_id else None
    return ("***-***-" + "".join(ch for ch in u.mobile if ch.isdigit())[-4:]) if u and u.mobile else None


async def _hold(s: AsyncSession, ctx, row: ChangeRisk) -> None:
    """SAM-319: stop the payments this change could enable, and ask for a call to a number on file."""
    exp = utcnow() + timedelta(days=HOLD_DAYS)
    lk = FraudLock(scope="permission", permission="payments.*", company_id=row.company_id, reason=f"Change risk hold: {row.summary}", case_ref=f"CR-{row.id[:8]}", source="change_risk", placed_by=getattr(ctx, "user_id", None),
                   expires_at=exp, status="active")
    s.add(lk)
    await s.flush()
    row.lock_ids_json = [lk.id]
    s.add(CallbackTask(change_risk_id=row.id, company_id=row.company_id, number_on_file=await _number_on_file(s, row.company_id), due_at=utcnow() + timedelta(hours=4)))
    ents.invalidate()
    await audit(s, ctx, "fraud.change_held", "change_risk", row.id, after={"change_type": row.change_type, "score": row.score, "rule": row.rule_key}, reason=f"{row.summary}. Payments are held until the client confirms.", company_id=row.company_id,
                actor_type=None if ctx else "system")


# ---- callbacks (SAM-319, 321) -------------------------------------------------------------------------------------------
async def decide_callback(s: AsyncSession, ctx, task_id: str, outcome: str, note: str) -> CallbackTask:
    t = await s.get(CallbackTask, task_id)
    if t is None or t.status != "open":
        raise AppError("NOT_FOUND", "There is no open callback with that id.")
    if outcome not in ("verified", "denied", "escalated") or len(note.strip()) < 5:
        raise AppError("VALIDATION_ERROR", "Say what the client told you, and choose verified, denied or escalated.")
    cr = await s.get(ChangeRisk, t.change_risk_id)
    t.status, t.outcome_note, t.done_by, t.done_at = outcome, note, ctx.user_id, utcnow()
    if outcome == "verified":
        for lid in cr.lock_ids_json:
            lk = await s.get(FraudLock, lid)
            if lk and lk.status == "active":
                lk.status, lk.released_by = "released", ctx.user_id
        cr.status = "released"
        ents.invalidate()
    elif outcome == "denied":  # the client did not make this change: it is reversed by hand, the actor is locked, the company's payments stay held for the fraud team
        cr.status = "reversed"
        if cr.actor_id:
            s.add(FraudLock(scope="user", user_id=cr.actor_id, company_id=cr.company_id, reason=f"Client denied a change: {cr.summary}", case_ref=f"CR-{cr.id[:8]}", source="change_risk", placed_by=ctx.user_id,
                            expires_at=utcnow() + timedelta(days=3), status="active"))
            ents.invalidate()
        publish(cr, kind="confirmed_fraud")
    else:
        cr.status = "escalated"
        publish(cr, kind="escalation")
    await audit(s, ctx, f"fraud.callback_{outcome}", "callback_task", t.id, after={"change": cr.id, "type": cr.change_type}, reason=note, company_id=cr.company_id)
    return t


# ---- FI-163: the fraud module exchange ------------------------------------------------------------------------------------
def publish(row: ChangeRisk, kind: str = "admin_event") -> None:
    """Out: one JSON line per admin event and score, in a file the fraud module can pick up. In-process adapter first; the file is for later integration."""
    try:
        EXCHANGE_DIR.mkdir(parents=True, exist_ok=True)
        line = {"at": utcnow().isoformat(timespec="seconds"), "kind": kind, "company_id": row.company_id, "change_type": row.change_type, "score": row.score, "band": row.band, "rule": row.rule_key, "status": row.status, "id": row.id}
        with (EXCHANGE_DIR / "admin_events.jsonl").open("a", encoding="utf-8") as f:
            f.write(json.dumps(line) + "\n")
    except OSError:  # the exchange folder is not available: the change still stands
        return


async def log_out(s: AsyncSession, row: ChangeRisk, kind: str = "admin_event") -> None:
    s.add(FraudSignal(direction="out", kind=kind, company_id=row.company_id, payload_json={"change_type": row.change_type, "score": row.score, "band": row.band, "id": row.id}, action_taken="Written to the exchange file"))


SIGNALS = ("lock_user", "lock_company", "lock_permission", "raise_approvals", "require_callback")


async def receive(s: AsyncSession, ctx, kind: str, company_id: str, *, user_id: str | None = None, permission: str | None = None, days: int = 3, reason: str = "Signal from the fraud module") -> FraudSignal:
    """In: a signal from the fraud module (or the simulator) turns into a lock, a raised approval count, or a callback rule. Each shows on the company timeline and in explain."""
    if kind not in SIGNALS:
        raise AppError("VALIDATION_ERROR", f"A signal is one of: {', '.join(SIGNALS)}.")
    co = await s.get(Company, company_id)
    if co is None:
        raise AppError("NOT_FOUND", "That company does not exist.")
    if not 1 <= days <= 30:
        raise AppError("VALIDATION_ERROR", "A signal lasts between 1 and 30 days.")
    until = utcnow() + timedelta(days=days)
    case = f"FM-{utcnow():%y%m%d%H%M}"
    if kind in ("lock_user", "lock_company", "lock_permission"):
        if kind == "lock_user" and not user_id:
            raise AppError("VALIDATION_ERROR", "Say which user to lock.")
        if kind == "lock_permission" and not permission:
            raise AppError("VALIDATION_ERROR", "Say which permission to lock.")
        s.add(FraudLock(scope=kind.split("_")[1], user_id=user_id, company_id=company_id, permission=permission, reason=reason, case_ref=case, source="fraud_module", placed_by=getattr(ctx, "user_id", None), expires_at=until, status="active"))
        ents.invalidate()
        action = f"Lock placed until {until:%Y-%m-%d}"
    else:
        st = dict(co.settings_json or {})
        if kind == "raise_approvals":
            st["approval_raise"] = {"until": until.date().isoformat(), "extra": 1, "case": case}
            action = f"One more approver on every payment until {until:%Y-%m-%d}"
        else:
            st["require_callback"] = {"until": until.date().isoformat(), "case": case}
            action = f"A callback on every payee change until {until:%Y-%m-%d}"
        co.settings_json = st
    sig = FraudSignal(direction="in", kind=kind, company_id=company_id, payload_json={"user_id": user_id, "permission": permission, "days": days, "reason": reason, "case": case}, action_taken=action)
    s.add(sig)
    await s.flush()
    await audit(s, ctx, "fraud.signal_received", "fraud_signal", sig.id, after={"kind": kind, "days": days, "case": case}, reason=reason, company_id=company_id)
    return sig


# ---- tuning (SAM-325) ------------------------------------------------------------------------------------------------
async def tuning(s: AsyncSession, days: int = 30) -> list[dict]:
    """Per rule: how many changes it held, how many callbacks were made, how many turned out to be fraud and how many were false alarms."""
    since = utcnow() - timedelta(days=days)
    rows = (await s.scalars(select(ChangeRisk).where(ChangeRisk.occurred_at >= since))).all()
    tasks = {t.change_risk_id: t for t in (await s.scalars(select(CallbackTask))).all()}
    out: dict[str, dict] = {}
    for r in rows:
        k = r.rule_key or f"score:{r.change_type}"
        o = out.setdefault(k, {"rule": k, "changes": 0, "holds": 0, "callbacks": 0, "confirmed_fraud": 0, "false_positives": 0})
        o["changes"] += 1
        if r.friction == "hold_callback":
            o["holds"] += 1
        t = tasks.get(r.id)
        if t and t.status != "open":
            o["callbacks"] += 1
            o["confirmed_fraud"] += 1 if t.status == "denied" else 0
            o["false_positives"] += 1 if t.status == "verified" else 0
    for o in out.values():
        o["false_positive_rate"] = round(o["false_positives"] / o["callbacks"] * 100) if o["callbacks"] else None
    return sorted(out.values(), key=lambda x: -x["holds"])


# ---- the event subscriber -------------------------------------------------------------------------------------------
from app.events.port import subscriber  # noqa: E402
from app.models.bank_admin import BizEvent  # noqa: E402


@subscriber("change_risk")
async def _on_event(s: AsyncSession, b: dict) -> None:
    """After an event commits: if it is an admin change at a company, score it. A failure here never touches the change itself."""
    if not b.get("company_id") or map_event(b["type"], {"x": "release admin"}) is None:  # cheap test on the type before reading the event
        return
    if await s.scalar(select(ChangeRisk.id).where(ChangeRisk.ref == b["id"])):
        return
    ev = await s.get(BizEvent, b["id"])
    payload = (ev.payload_json if ev else None) or {}
    amount = None
    try:
        amount = Decimal(str(payload.get("amount"))) if payload.get("amount") is not None else None
    except Exception:  # noqa: BLE001
        amount = None
    ct = map_event(b["type"], payload, amount)
    if ct:
        await observe(s, None, b["company_id"], b.get("actor_id") if b.get("actor_type") in ("client", "client_user", "bank", "staff") else None, ct, ref=b["id"], extra={"session_risk": b.get("risk_score")})
