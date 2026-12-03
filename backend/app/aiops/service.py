"""AIOps and real-time payment flow monitoring (SPEC_BANK_ADMIN 5.4).

Every payment already writes a status event. A flow is those events read as hops: the hop an item waits in is named by its status (config.yaml). `sync_flows` keeps one `flow_event`
row per payment per hop, with the time spent there. Everything else (metrics, stuck items, anomalies, SLA prediction, partner health) is computed from those rows, so the screen, the alerts and
the reports always agree. Faults from the dev panel write extra rows marked with the fault id; clearing the fault removes them."""
from __future__ import annotations

import statistics
from collections import defaultdict
from datetime import datetime, timedelta
from functools import lru_cache
from pathlib import Path

import yaml
from sqlalchemy import delete, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import audit
from app.core.calendars import calendars
from app.core.clock import clock
from app.core.errors import AppError
from app.core.types import utcnow, uuid7
from app.models.comms import Bulletin
from app.models.fileops import StaffNotice
from app.models.identity import Company
from app.models.ops30 import AiopsAlert, FlowEvent, OpsIncident, RunbookRun, SimFault
from app.models.payments import Payment, PaymentEvent

ROOT = Path(__file__).resolve().parent
SEND_RAILS = {"ach": ("ach_credit", "ach_debit"), "ach_same_day": ("ach_credit", "ach_debit"), "wire_domestic": ("wire_domestic",), "wire_intl": ("wire_intl",), "book": ("book",), "check": ("check",)}
PRE_SEND = ("hub_accept", "screening", "core_posting")
TERMINAL = ("settlement", "returns")


@lru_cache(maxsize=1)
def cfg() -> dict:
    return yaml.safe_load((ROOT / "config.yaml").read_text(encoding="utf-8"))


@lru_cache(maxsize=1)
def runbooks() -> dict[str, dict]:
    return {d["id"]: d for d in (yaml.safe_load(f.read_text(encoding="utf-8")) for f in sorted((ROOT / "runbooks").glob("*.yaml")))}


def expected_s(rail: str, hop: str) -> int | None:
    e = cfg()["expected"]
    return (e["by_rail"].get(rail) or {}).get(hop) or e["default"].get(hop)


def partner_of(rail: str, hop: str) -> str:
    p = cfg()["hops"][hop]["partner"]
    return cfg()["network_partner"].get(rail, "NETWORK") if p == "NETWORK" else p


def _pct(vals: list[float], q: float) -> float | None:
    if not vals:
        return None
    v = sorted(vals)
    return v[min(len(v) - 1, max(0, int(round(q * len(v) + 0.5)) - 1))]


def _aware(d: datetime) -> datetime:
    return d if d.tzinfo else d.replace(tzinfo=utcnow().tzinfo)


# ---- flow tracking (SAM-250) --------------------------------------------------------------------------
async def sync_flows(s: AsyncSession, now: datetime | None = None, days: int = 14) -> dict:
    """Read payment status events as hops. Idempotent: a row is keyed by payment, hop and entry time, and is updated when the item leaves the hop."""
    now = now or clock.now()
    c = cfg()
    status_hop, rejected = c["status_hop"], set(c["rejected_status"])
    since = now - timedelta(days=days)
    pays = {p.id: p for p in (await s.scalars(select(Payment).where(or_(Payment.updated_at >= since, Payment.status.in_(("PENDING_APPROVAL", "APPROVED", "VALIDATING", "SCREENING", "PENDING_RELEASE", "AWAITING_TRANSMISSION", "TRANSMITTED", "ACKNOWLEDGED")))))).all()}
    if not pays:
        return {"flows": 0, "rows": 0}
    events: dict[str, list[PaymentEvent]] = defaultdict(list)
    for e in (await s.scalars(select(PaymentEvent).where(PaymentEvent.payment_id.in_(list(pays))).order_by(PaymentEvent.at))).all():
        events[e.payment_id].append(e)
    have: dict[tuple, FlowEvent] = {}
    for r in (await s.scalars(select(FlowEvent).where(FlowEvent.flow_id.in_(list(pays)), FlowEvent.sim_fault_id.is_(None)))).all():
        have[(r.flow_id, r.hop, int(_aware(r.entered_at).timestamp()))] = r
    added = 0
    for pid, evs in events.items():
        p = pays[pid]
        segs: list[dict] = []
        for e in evs:
            at = _aware(e.at)
            if e.to_status in status_hop:
                hop = status_hop[e.to_status]
                if segs and segs[-1]["hop"] == hop and segs[-1]["out"] is None:
                    continue
                if segs and segs[-1]["out"] is None:
                    segs[-1].update(left=at, out="passed")
                segs.append({"hop": hop, "enter": at, "left": None, "out": None})
            elif segs and segs[-1]["out"] is None:
                segs[-1].update(left=at, out="rejected" if (e.to_status in rejected or e.to_status == "REJECTED_BY_APPROVER") else "passed")
        for sg in segs:
            if sg["hop"] in TERMINAL:
                sg.update(left=sg["enter"], out="returned" if sg["hop"] == "returns" else "passed")
            out = sg["out"] or "in_flight"
            lat = int((sg["left"] - sg["enter"]).total_seconds()) if sg["left"] else None
            k = (pid, sg["hop"], int(sg["enter"].timestamp()))
            row = have.get(k)
            if row is None:
                have[k] = FlowEvent(id=uuid7(), flow_id=pid, kind="payment", company_id=p.company_id, rail=p.rail, hop=sg["hop"], partner=partner_of(p.rail, sg["hop"]), entered_at=sg["enter"], left_at=sg["left"], outcome=out, amount=p.amount, latency_s=lat)
                s.add(have[k])  # kept in `have` so a repeat of the same hop at the same second in one batch is not added twice
                added += 1
            elif row.outcome != out or row.latency_s != lat:
                row.outcome, row.left_at, row.latency_s = out, sg["left"], lat
    await s.flush()
    return {"flows": len(events), "rows": added}


async def _rows(s: AsyncSession, since: datetime) -> list[FlowEvent]:
    return list((await s.scalars(select(FlowEvent).where(or_(FlowEvent.outcome == "in_flight", FlowEvent.entered_at >= since)))).all())


async def metrics(s: AsyncSession, now: datetime | None = None, hours: int = 24) -> dict:
    """SAM-251: per rail and hop, items in flight, throughput per minute, latency p50 and p95, reject and return rates."""
    now = now or clock.now()
    rows = await _rows(s, now - timedelta(hours=hours))
    by: dict[tuple[str, str], list[FlowEvent]] = defaultdict(list)
    for r in rows:
        by[(r.rail, r.hop)].append(r)
    hour_ago = now - timedelta(hours=1)
    out = []
    for (rail, hop), rs in sorted(by.items(), key=lambda kv: (kv[0][0], list(cfg()["hops"]).index(kv[0][1]))):
        done = [r for r in rs if r.outcome != "in_flight"]
        lat = [r.latency_s for r in rs if r.outcome == "passed" and r.latency_s is not None and hop not in TERMINAL]
        rej = sum(1 for r in done if r.outcome == "rejected")
        ret = sum(1 for r in done if r.outcome == "returned")
        passed = sum(1 for r in done if r.outcome == "passed")
        tp = sum(1 for r in done if r.outcome == "passed" and r.left_at and _aware(r.left_at) >= hour_ago)
        exp = expected_s(rail, hop)
        stuck = sum(1 for r in rs if r.outcome == "in_flight" and exp and (now - _aware(r.entered_at)).total_seconds() > exp)
        out.append({"rail": rail, "hop": hop, "label": cfg()["hops"][hop]["label"], "partner": partner_of(rail, hop), "in_flight": sum(1 for r in rs if r.outcome == "in_flight"), "stuck": stuck,
                    "throughput_per_min": round(tp / 60, 2), "p50_s": _pct(lat, 0.5), "p95_s": _pct(lat, 0.95), "total": len(rs), "passed": passed,
                    "reject_rate": round(rej / (passed + rej), 4) if passed + rej else None, "return_rate": round(ret / (passed + ret), 4) if hop == "settlement" and passed + ret else None})
    return {"as_of": now.isoformat(), "hours": hours, "hops": [{"id": h, **v} for h, v in cfg()["hops"].items()], "items": out}


async def stuck_items(s: AsyncSession, now: datetime | None = None, rail: str | None = None, hop: str | None = None, limit: int = 200) -> list[dict]:
    """SAM-252: an item that has waited at a hop longer than its expected time, oldest first."""
    now = now or clock.now()
    q = select(FlowEvent).where(FlowEvent.outcome == "in_flight")
    if rail:
        q = q.where(FlowEvent.rail == rail)
    if hop:
        q = q.where(FlowEvent.hop == hop)
    names = {c.id: c.name for c in (await s.scalars(select(Company))).all()}
    out = []
    for r in (await s.scalars(q)).all():
        exp = expected_s(r.rail, r.hop)
        if not exp:
            continue
        age = int((now - _aware(r.entered_at)).total_seconds())
        if age > exp:
            out.append({"flow_id": r.flow_id, "rail": r.rail, "hop": r.hop, "company": names.get(r.company_id, "Simulated") if r.company_id else "Simulated", "amount": str(r.amount) if r.amount is not None else None,
                        "age_s": age, "expected_s": exp, "partner": r.partner, "simulated": bool(r.sim_fault_id)})
    return sorted(out, key=lambda x: -x["age_s"])[:limit]


async def hop_items(s: AsyncSession, rail: str, hop: str, now: datetime | None = None, limit: int = 50) -> list[dict]:
    """SAM-251: click a hop to see the items waiting there."""
    now = now or clock.now()
    names = {c.id: c.name for c in (await s.scalars(select(Company))).all()}
    rows = (await s.scalars(select(FlowEvent).where(FlowEvent.rail == rail, FlowEvent.hop == hop, FlowEvent.outcome == "in_flight").order_by(FlowEvent.entered_at).limit(limit))).all()
    return [{"flow_id": r.flow_id, "company": names.get(r.company_id, "Simulated") if r.company_id else "Simulated", "amount": str(r.amount) if r.amount is not None else None, "age_s": int((now - _aware(r.entered_at)).total_seconds()),
             "expected_s": expected_s(rail, hop), "simulated": bool(r.sim_fault_id)} for r in rows]


# ---- anomalies (SAM-253) ------------------------------------------------------------------------------
def _band(hist: list[float], measure: str, k: float, floors: dict) -> tuple[float, float, float]:
    med = statistics.median(hist)
    mad = statistics.median([abs(x - med) for x in hist]) * 1.4826
    scale = max(mad, 0.1 * abs(med), floors[measure])
    return med, med - k * scale, med + k * scale


async def anomalies(s: AsyncSession, now: datetime | None = None) -> list[dict]:
    """Compare the last hour with the same hour on the same weekday for the last N weeks (median plus or minus k times the scaled MAD, as in AIR-15)."""
    now = now or clock.now()
    a = cfg()["anomaly"]
    weeks, k, floors = a["weeks"], a["k"], a["floors"]
    rows = list((await s.scalars(select(FlowEvent).where(FlowEvent.entered_at >= now - timedelta(weeks=weeks, hours=1)))).all())
    groups: dict[tuple, list[FlowEvent]] = defaultdict(list)
    for r in rows:
        groups[("hop", r.rail, r.hop)].append(r)
        if r.hop == "approvals" and r.company_id:
            groups[("client", r.company_id, "approvals")].append(r)
    names = {c.id: c.name for c in (await s.scalars(select(Company))).all()}
    out = []

    def slot(rs: list[FlowEvent], w: int) -> list[FlowEvent]:
        end = now - timedelta(weeks=w)
        return [r for r in rs if end - timedelta(hours=1) < _aware(r.entered_at) <= end]

    for key, rs in groups.items():
        cur = slot(rs, 0)
        series = [slot(rs, w) for w in range(1, weeks + 1)]
        dim, who, hop = key
        label = f"{who} at {cfg()['hops'][hop]['label']}" if dim == "hop" else names.get(who, "A client")
        # volume
        hist = [float(len(x)) for x in series]
        med, lo, hi = _band(hist, "volume", k, floors)
        obs = float(len(cur))
        if obs > hi or (med >= a["min_observed_volume"] and obs < lo):
            out.append({"kind": "anomaly", "measure": "volume", "rail": who if dim == "hop" else None, "hop": hop if dim == "hop" else None, "company_id": who if dim == "client" else None, "observed": obs, "low": max(lo, 0), "high": hi, "label": label,
                        "message": f"Volume for {label} is {int(obs)} in the last hour. Usual range is {max(lo, 0):.0f} to {hi:.0f}."})
        if dim != "hop" or len(cur) < a["min_observed_volume"]:
            continue
        # reject rate: baseline from the same slot; fall back to the longer-run rate when too few past slots had items
        def rate(xs: list[FlowEvent]) -> float | None:
            done = [r for r in xs if r.outcome in ("passed", "rejected")]
            return sum(1 for r in done if r.outcome == "rejected") / len(done) if done else None

        past = [x for x in (rate(y) for y in series) if x is not None]
        if len(past) < a["min_points"]:
            older = [r for r in rs if r not in cur and r.outcome in ("passed", "rejected")]
            base = (sum(1 for r in older if r.outcome == "rejected") / len(older)) if older else 0.0
            past = [base] * a["min_points"]
        med, lo, hi = _band(past, "reject_rate", k, floors)
        cr = rate(cur)
        if cr is not None and cr > hi:
            out.append({"kind": "anomaly", "measure": "reject_rate", "rail": who, "hop": hop, "company_id": None, "observed": round(cr, 4), "low": max(lo, 0), "high": round(hi, 4), "label": label,
                        "message": f"Reject rate for {label} is {cr * 100:.0f}%. Usual range is up to {hi * 100:.0f}%."})
        lat = [float(r.latency_s) for r in cur if r.outcome == "passed" and r.latency_s is not None]
        past_lat = [x for x in ((statistics.median([float(r.latency_s) for r in y if r.outcome == "passed" and r.latency_s is not None]) if any(r.outcome == "passed" and r.latency_s is not None for r in y) else None) for y in series) if x is not None]
        if lat and len(past_lat) >= a["min_points"] and hop not in TERMINAL:
            med, lo, hi = _band(past_lat, "latency_p50", k, floors)
            o = statistics.median(lat)
            if o > hi:
                out.append({"kind": "anomaly", "measure": "latency_p50", "rail": who, "hop": hop, "company_id": None, "observed": o, "low": max(lo, 0), "high": hi, "label": label,
                            "message": f"Time at {label} is {o:.0f} seconds (median). Usual range is up to {hi:.0f}."})
    return out


# ---- SLA prediction (SAM-254) -------------------------------------------------------------------------
async def predict_sla(s: AsyncSession, now: datetime | None = None) -> list[dict]:
    """For each cut-off, will the items still before the network clear by the cut-off minus the safety margin, at the throughput of the last hour?"""
    now = now or clock.now()
    margin = cfg()["sla"]["safety_margin_minutes"]
    rows = await _rows(s, now - timedelta(hours=2))
    out = []
    for c in sorted(calendars.cutoffs, key=lambda c: (c.rail, c.product)):
        pr = SEND_RAILS.get(c.rail)
        if not pr:
            continue
        st = calendars.cutoff_status(pr[0], now, c.product)
        if not st["business_day"] or not st["open"] or st["minutes_left"] is None:
            continue
        pend = [r for r in rows if r.rail in pr and r.hop in PRE_SEND and r.outcome == "in_flight"]
        done = sum(1 for r in rows if r.rail in pr and r.hop == "core_posting" and r.outcome == "passed" and r.left_at and _aware(r.left_at) >= now - timedelta(hours=1))
        tp = done / 60
        need = (len(pend) / tp) if tp > 0 else (None if pend else 0.0)
        left = st["minutes_left"]
        breach = bool(pend) and (need is None or need > left - margin)
        out.append({"rail": c.rail, "label": c.label, "cutoff": st["cutoff"], "minutes_left": left, "pending": len(pend), "throughput_per_min": round(tp, 2), "projected_minutes": round(need, 1) if need is not None else None,
                    "margin_minutes": margin, "breach_predicted": breach,
                    "message": (f"{len(pend)} items are still before the network for {c.label}. At the last hour's pace they will not clear {margin} minutes before the {st['cutoff']} cut-off." if breach else f"On track for {c.label}.")})
    return out


# ---- partners (SAM-258) -------------------------------------------------------------------------------
async def faults_active(s: AsyncSession) -> list[SimFault]:
    return list((await s.scalars(select(SimFault).where(SimFault.active.is_(True)))).all())


async def partners(s: AsyncSession, now: datetime | None = None) -> list[dict]:
    now = now or clock.now()
    rows = await _rows(s, now - timedelta(hours=24))
    down = {f.partner for f in await faults_active(s) if f.kind == "partner_down" and f.partner}
    names = {p for h in cfg()["hops"].values() for p in [h["partner"]] if p != "NETWORK"} | set(cfg()["network_partner"].values()) | down
    by: dict[str, list[FlowEvent]] = defaultdict(list)
    for r in rows:
        by[partner_of(r.rail, r.hop)].append(r)
    out = []
    for name in sorted(names):
        rs = by.get(name, [])
        done = [r for r in rs if r.outcome in ("passed", "rejected")]
        err = sum(1 for r in done if r.outcome == "rejected") / len(done) if done else 0.0
        lat = [r.latency_s for r in rs if r.outcome == "passed" and r.latency_s is not None and r.hop not in TERMINAL]
        stuck = sum(1 for r in rs if r.outcome == "in_flight" and (expected_s(r.rail, r.hop) or 10**9) < (now - _aware(r.entered_at)).total_seconds())
        status = "down" if name in down else ("degraded" if (len(done) >= 5 and err >= 0.2) or stuck >= 5 else "up")
        out.append({"partner": name, "status": status, "last_message_at": max((_aware(r.entered_at) for r in rs), default=None), "error_rate": round(err, 4), "p95_s": _pct([float(x) for x in lat], 0.95), "in_flight": sum(1 for r in rs if r.outcome == "in_flight"), "stuck": stuck})
    for o in out:
        o["last_message_at"] = o["last_message_at"].isoformat() if o["last_message_at"] else None
    return out


# ---- simulated faults (SAM-259) -----------------------------------------------------------------------
FAULT_KINDS = ("slow_hop", "drop_acks", "raise_rejects", "partner_down")


async def inject_fault(s: AsyncSession, ctx, kind: str, rail: str | None, hop: str | None, partner: str | None, factor: float = 4.0, now: datetime | None = None) -> dict:
    now = now or clock.now()
    from decimal import Decimal

    if kind not in FAULT_KINDS:
        raise AppError("VALIDATION_ERROR", f"A fault is one of: {', '.join(FAULT_KINDS)}.")
    hops = cfg()["hops"]
    if kind in ("slow_hop", "raise_rejects") and (not rail or hop not in hops):
        raise AppError("VALIDATION_ERROR", "Choose a rail and a hop.")
    if kind == "drop_acks":
        rail, hop = rail or "ach_credit", "network_send"
    if kind == "partner_down":
        if not partner:
            raise AppError("VALIDATION_ERROR", "Choose a partner.")
        rail = next((r for r, p in cfg()["network_partner"].items() if p == partner), rail or "ach_credit")
        hop = "network_send" if partner not in ("PAY_HUB", "SCREENING", "CORE") else next(h for h, v in hops.items() if v["partner"] == partner)
    f = SimFault(id=uuid7(), kind=kind, rail=rail, hop=hop, partner=partner or partner_of(rail, hop), factor=Decimal(str(factor)), active=True)
    s.add(f)
    await s.flush()
    exp = expected_s(rail, hop) or 600
    n = 0

    def add(entered: datetime, left: datetime | None, outcome: str) -> None:
        nonlocal n
        n += 1
        s.add(FlowEvent(id=uuid7(), flow_id=uuid7(), kind="payment", company_id=None, rail=rail, hop=hop, partner=partner_of(rail, hop), entered_at=entered, left_at=left, outcome=outcome, amount=Decimal(1000 + 137 * n),
                        latency_s=int((left - entered).total_seconds()) if left else None, sim_fault_id=f.id))

    if kind in ("slow_hop", "drop_acks", "partner_down"):
        for i in range(12):
            add(now - timedelta(seconds=int(exp * float(factor)) + 30 * i), None, "in_flight")
    else:
        for i in range(30):
            add(now - timedelta(minutes=10 - i // 4, seconds=i), now - timedelta(minutes=9 - i // 4), "rejected")
        for i in range(10):
            add(now - timedelta(minutes=8, seconds=i), now - timedelta(minutes=7), "passed")
    await audit(s, ctx, "aiops.fault_injected", "sim_fault", f.id, after={"kind": kind, "rail": rail, "hop": hop, "partner": f.partner, "rows": n}, reason="Dev panel simulation")
    return {"id": f.id, "kind": kind, "rail": rail, "hop": hop, "partner": f.partner, "rows": n}


async def clear_fault(s: AsyncSession, ctx, fault_id: str) -> dict:
    f = await s.get(SimFault, fault_id)
    if f is None or not f.active:
        raise AppError("NOT_FOUND", "That fault is not active.")
    res = await s.execute(delete(FlowEvent).where(FlowEvent.sim_fault_id == f.id))
    f.active, f.ended_at = False, utcnow()
    await audit(s, ctx, "aiops.fault_cleared", "sim_fault", f.id, after={"rows_removed": res.rowcount}, reason="Dev panel simulation ended")
    return {"id": f.id, "removed": res.rowcount}


# ---- alerts, runbooks and incidents (SAM-252..257) ----------------------------------------------------
def _sev(kind: str, measure: str) -> str:
    return "high" if kind in ("partner", "sla") else ("medium" if kind == "stuck" or measure == "reject_rate" else "low")


async def _upsert_alert(s: AsyncSession, ctx, key: str, **f) -> tuple[AiopsAlert, bool]:
    a = await s.scalar(select(AiopsAlert).where(AiopsAlert.key == key, AiopsAlert.status != "resolved"))
    if a:
        for k, v in f.items():
            setattr(a, k, v)
        return a, False
    a = AiopsAlert(id=uuid7(), key=key, status="open", **f)
    s.add(a)
    await s.flush()
    s.add(StaffNotice(id=uuid7(), kind="aiops", severity={"high": "error", "medium": "warn"}.get(a.severity, "info"), title=a.message[:200], body=None, link="/backoffice/sam/flow", team="Payments Ops", dedupe_key=f"aiops:{key}"))
    if ctx is not None:
        await audit(s, ctx, "aiops.alert_opened", "aiops_alert", a.id, after={"kind": a.kind, "key": key, "alert_id": a.id}, reason="Flow monitor")
    return a, True


async def detect(s: AsyncSession, ctx=None, now: datetime | None = None) -> dict:
    """BJ-40: sync flows, then raise, update and resolve alerts, group them into candidate incidents and run any step the policy lets run on its own."""
    now = now or clock.now()
    synced = await sync_flows(s, now)
    seen: set[str] = set()
    opened = 0
    for an in await anomalies(s, now):
        key = f"anomaly:{an['rail'] or an['company_id']}:{an['hop'] or '-'}:{an['measure']}"
        seen.add(key)
        _, new = await _upsert_alert(s, ctx, key, kind="anomaly", rail=an["rail"], hop=an["hop"], company_id=an["company_id"], measure=an["measure"], expected_low=an["low"], expected_high=an["high"], observed=an["observed"],
                                     severity=_sev("anomaly", an["measure"]), message=an["message"], detail_json={"label": an["label"]})
        opened += new
    groups: dict[tuple, list[dict]] = defaultdict(list)
    for it in await stuck_items(s, now):
        groups[(it["rail"], it["hop"])].append(it)
    for (rail, hop), its in groups.items():
        key = f"stuck:{rail}:{hop}"
        seen.add(key)
        label = cfg()["hops"][hop]["label"]
        _, new = await _upsert_alert(s, ctx, key, kind="stuck", rail=rail, hop=hop, partner=partner_of(rail, hop), measure="stuck_items", expected_low=0, expected_high=0, observed=len(its), severity="medium",
                                     message=f"{len(its)} {rail.replace('_', ' ')} items have waited at {label} longer than expected. The oldest has waited {its[0]['age_s'] // 60} minutes.", detail_json={"oldest_s": its[0]["age_s"], "flow_ids": [i["flow_id"] for i in its[:10]]})
        opened += new
    for p in await predict_sla(s, now):
        if p["breach_predicted"]:
            key = f"sla:{p['rail']}"
            seen.add(key)
            _, new = await _upsert_alert(s, ctx, key, kind="sla", rail=p["rail"], measure="minutes_short", expected_low=None, expected_high=p["minutes_left"], observed=p["projected_minutes"], severity="high", message=p["message"], detail_json=p)
            opened += new
    for pt in await partners(s, now):
        if pt["status"] == "down":
            key = f"partner:{pt['partner']}"
            seen.add(key)
            _, new = await _upsert_alert(s, ctx, key, kind="partner", partner=pt["partner"], measure="status", severity="high", message=f"{pt['partner']} is not responding.", detail_json=pt)
            opened += new
    resolved = 0
    for a in (await s.scalars(select(AiopsAlert).where(AiopsAlert.status.in_(("open", "acknowledged"))))).all():
        if a.key not in seen:
            a.status = "resolved"
            resolved += 1
    await s.flush()
    inc = await correlate(s, ctx, now)
    auto = 0
    for a in (await s.scalars(select(AiopsAlert).where(AiopsAlert.status == "open"))).all():
        auto += await propose_steps(s, ctx, a)
    return {**synced, "alerts_opened": opened, "alerts_resolved": resolved, "incidents_proposed": inc, "steps_auto_run": auto}


def _trigger_match(rb: dict, a: AiopsAlert) -> bool:
    t = rb["trigger"]
    return t.get("kind") == a.kind and t.get("hop", a.hop) == a.hop and t.get("measure", a.measure) == a.measure


async def propose_steps(s: AsyncSession, ctx, a: AiopsAlert) -> int:
    """SAM-255, SAM-256: write the matching runbook's steps for this alert, and run the ones the policy allows to run on their own."""
    from app.policy import store

    rb = next((r for r in runbooks().values() if _trigger_match(r, a)), None)
    if rb is None or await s.scalar(select(RunbookRun.id).where(RunbookRun.alert_id == a.id).limit(1)):
        return 0
    ran = 0
    for i, st in enumerate(rb["steps"], 1):
        run = RunbookRun(id=uuid7(), runbook_id=rb["id"], step_no=i, step_type=st["type"], risk=st["risk"], alert_id=a.id, params_json={**(st.get("params") or {}), "text": st["text"], "auto": bool(st.get("auto"))}, mode="manual", status="proposed")
        s.add(run)
        await s.flush()
        prior = await s.scalar(select(RunbookRun.id).where(RunbookRun.alert_id == a.id, RunbookRun.step_type == st["type"], RunbookRun.status == "done").limit(1))
        dec = await store.decide(s, "alert.runbook_auto", {"risk": st["risk"], "runbook_auto": bool(st.get("auto")), "prior_runs_of_step": 1 if prior else 0}, "aiops_alert", a.id)
        if dec.decision == "allow":
            run.mode = "auto"
            await execute(s, ctx, run, a)
            ran += 1
    return ran


async def execute(s: AsyncSession, ctx, run: RunbookRun, a: AiopsAlert | None = None) -> None:
    """Simulated effects, each written as an event. Hold and release can be undone; the rest cannot."""
    a = a or (await s.get(AiopsAlert, run.alert_id) if run.alert_id else None)
    t, res = run.step_type, {}
    if t == "retry":
        res = {"resent": int((a.detail_json or {}).get("flow_ids") and len(a.detail_json["flow_ids"]) or (a.observed or 0)) if a else 0, "note": "Messages sent again once."}
    elif t == "notify":
        to = run.params_json.get("to", "ops_team")
        s.add(StaffNotice(id=uuid7(), kind="aiops", severity="info", title=(run.params_json.get("text") or "Flow monitor")[:200], body=(a.message if a else None), link="/backoffice/sam/flow", team="Payments Ops" if to != "clients" else "Client Service", dedupe_key=f"aiops-run:{run.id}"))
        res = {"notified": to}
    elif t == "hold":
        res = {"held": run.params_json.get("scope", "hop"), "rail": a.rail if a else None, "hop": a.hop if a else None, "partner": a.partner if a else None}
    elif t == "release":
        res = {"released": run.params_json.get("scope", "hop")}
    elif t == "reroute":
        res = {"rerouted_to": run.params_json.get("to", "alternate_channel"), "note": "Only rails with an alternate channel can reroute."}
    elif t == "wait_for":
        res = {"wait_minutes": int(run.params_json.get("minutes", 15))}
    elif t == "open_incident":
        inc = await open_incident_for(s, ctx, a, accepted=True) if a else None
        res = {"incident_id": inc.id if inc else None}
        run.incident_id = inc.id if inc else None
    run.status, run.result_json = "done", res
    if ctx is not None:
        await audit(s, ctx, "aiops.runbook_step_run", "runbook_run", run.id, after={"runbook_id": run.runbook_id, "alert_id": run.alert_id or "", "step": t, "mode": run.mode}, reason=f"Runbook {run.runbook_id} step {run.step_no}")
    await s.flush()


async def decide_step(s: AsyncSession, ctx, run_id: str, approve: bool, can_approve_high: bool) -> RunbookRun:
    run = await s.get(RunbookRun, run_id)
    if run is None or run.status != "proposed":
        raise AppError("NOT_FOUND", "There is no proposed step with that id.")
    if approve and run.risk == "high" and not can_approve_high:
        raise AppError("FORBIDDEN", "A supervisor has to approve a high-risk step.")
    if not approve:
        run.status, run.decided_by = "rejected", ctx.user_id
        await audit(s, ctx, "aiops.runbook_step_rejected", "runbook_run", run.id, after={"runbook_id": run.runbook_id, "step": run.step_type}, reason="Operator declined the step")
        return run
    run.decided_by, run.mode = ctx.user_id, "manual"
    await execute(s, ctx, run)
    return run


async def reverse_step(s: AsyncSession, ctx, run_id: str) -> RunbookRun:
    run = await s.get(RunbookRun, run_id)
    if run is None or run.status != "done":
        raise AppError("NOT_FOUND", "There is no finished step with that id.")
    if run.step_type not in ("hold", "reroute"):
        raise AppError("INVALID_STATE", f"A {run.step_type.replace('_', ' ')} step cannot be undone.")
    run.status = "reversed"
    run.result_json = {**run.result_json, "reversed_at": utcnow().isoformat(), "reversed_by": ctx.user_id}
    await audit(s, ctx, "aiops.runbook_step_reversed", "runbook_run", run.id, after={"runbook_id": run.runbook_id, "step": run.step_type}, reason="Operator undid the step")
    return run


async def correlate(s: AsyncSession, ctx, now: datetime | None = None, window_min: int = 60) -> int:
    """SAM-257: open alerts that share a component inside the window become one candidate incident with a probable cause."""
    now = now or clock.now()
    open_alerts = [a for a in (await s.scalars(select(AiopsAlert).where(AiopsAlert.status.in_(("open", "acknowledged"))))).all() if a.incident_id is None]
    comp: dict[tuple[int, str], list[AiopsAlert]] = defaultdict(list)
    for a in open_alerts:  # a named partner is the stronger shared cause, so partner groups are formed before rail groups
        if a.partner:
            comp[(0, a.partner)].append(a)
        comp[(1, a.rail or "platform")].append(a)
    made = 0
    taken: set[str] = set()
    for (_prio, name), al in sorted(comp.items(), key=lambda kv: (kv[0][0], -len(kv[1]))):
        al = [a for a in al if a.id not in taken and (now - _aware(a.created_at)).total_seconds() <= window_min * 60 + 86400 * 365]
        existing = await s.scalar(select(OpsIncident).where(OpsIncident.component == name, OpsIncident.status.in_(("candidate", "open"))))
        if existing is None and len(al) < 2:
            continue
        inc = existing or OpsIncident(id=uuid7(), title="", component=name, probable_cause="", status="candidate", alert_ids_json=[], rails_json=[], timeline_json=[])
        if existing is None:
            s.add(inc)
            made += 1
        ids = list(inc.alert_ids_json)
        for a in al:
            if a.id not in ids:
                ids.append(a.id)
            a.incident_id = inc.id
            taken.add(a.id)
        inc.alert_ids_json = ids
        inc.rails_json = sorted({a.rail for a in al if a.rail} | set(inc.rails_json))
        inc.title, inc.probable_cause = _cause(name, al)
        inc.banner_text = f"We are seeing delays on {', '.join(r.replace('_', ' ') for r in inc.rails_json) or name}. Your payments are safe. We will update this notice." if inc.status == "candidate" else inc.banner_text
        inc.timeline_json = [*inc.timeline_json, {"at": now.isoformat(), "what": f"{len(al)} alert{'s' if len(al) != 1 else ''} grouped under {name}."}]
    await s.flush()
    return made


def _cause(name: str, al: list[AiopsAlert]) -> tuple[str, str]:
    kinds = {a.kind for a in al}
    if "partner" in kinds:
        return f"{name} is down", f"{name} is not responding, and the other alerts on {name} follow from that."
    if "stuck" in kinds and any(a.hop == "network_send" for a in al):
        return f"Acknowledgements are slow on {name}", f"Messages were sent but acknowledgements are not coming back from {name}."
    if any(a.measure == "reject_rate" for a in al):
        return f"Rejects are rising on {name}", f"Rejects at {name} are above the usual range. Check the most recent format or limit change."
    return f"Several alerts on {name}", f"{len(al)} alerts share {name}. Check the component first."


async def open_incident_for(s: AsyncSession, ctx, a: AiopsAlert, accepted: bool = False) -> OpsIncident:
    inc = await s.get(OpsIncident, a.incident_id) if a.incident_id else None
    if inc is None:
        name = a.partner or a.rail or "platform"
        title, cause = _cause(name, [a])
        inc = OpsIncident(id=uuid7(), title=title, component=name, rails_json=[a.rail] if a.rail else [], status="candidate", probable_cause=cause, alert_ids_json=[a.id], banner_text=f"We are seeing delays on {(a.rail or name).replace('_', ' ')}. Your payments are safe. We will update this notice.", timeline_json=[])
        s.add(inc)
        await s.flush()
        a.incident_id = inc.id
    if accepted and inc.status == "candidate":
        inc.status = "open"
        inc.timeline_json = [*inc.timeline_json, {"at": utcnow().isoformat(), "what": "Incident opened."}]
    return inc


async def decide_incident(s: AsyncSession, ctx, iid: str, accept: bool) -> OpsIncident:
    inc = await s.get(OpsIncident, iid)
    if inc is None or inc.status != "candidate":
        raise AppError("NOT_FOUND", "There is no candidate incident with that id.")
    inc.status = "open" if accept else "dismissed"
    inc.decided_by = ctx.user_id
    inc.timeline_json = [*inc.timeline_json, {"at": utcnow().isoformat(), "what": "Operator accepted the incident." if accept else "Operator dismissed the candidate."}]
    if not accept:
        for a in (await s.scalars(select(AiopsAlert).where(AiopsAlert.incident_id == inc.id))).all():
            a.incident_id = None
    await audit(s, ctx, "aiops.incident_decided", "ops_incident", inc.id, after={"accepted": accept, "component": inc.component}, reason="Operator decision")
    return inc


async def confirm_banner(s: AsyncSession, ctx, iid: str, text: str | None) -> OpsIncident:
    """SAM-260: the suggested client banner goes out only when an operator confirms it."""
    inc = await s.get(OpsIncident, iid)
    if inc is None or inc.status not in ("open", "candidate"):
        raise AppError("NOT_FOUND", "There is no open incident with that id.")
    if inc.banner_status == "confirmed":
        raise AppError("INVALID_STATE", "The banner is already showing.")
    body = (text or inc.banner_text or "").strip()
    if not body:
        raise AppError("VALIDATION_ERROR", "Write the banner text first.")
    b = Bulletin(id=uuid7(), title="Service notice", body_md=body, priority="important", audience_json={"segments": [], "company_ids": []}, banner=True, created_by=ctx.user_id)
    s.add(b)
    inc.banner_status, inc.banner_text, inc.banner_announcement_id = "confirmed", body, b.id
    inc.timeline_json = [*inc.timeline_json, {"at": utcnow().isoformat(), "what": "Client banner confirmed."}]
    await audit(s, ctx, "aiops.banner_confirmed", "ops_incident", inc.id, after={"component": inc.component}, reason="Operator confirmed the client banner")
    return inc


async def resolve_incident(s: AsyncSession, ctx, iid: str) -> OpsIncident:
    inc = await s.get(OpsIncident, iid)
    if inc is None or inc.status != "open":
        raise AppError("NOT_FOUND", "There is no open incident with that id.")
    inc.status = "resolved"
    if inc.banner_announcement_id:
        b = await s.get(Bulletin, inc.banner_announcement_id)
        if b:
            b.end_at = utcnow()
        inc.banner_status = "cleared"
    inc.timeline_json = [*inc.timeline_json, {"at": utcnow().isoformat(), "what": "Incident resolved."}]
    inc.report_json = await incident_report(s, inc)
    await audit(s, ctx, "aiops.incident_resolved", "ops_incident", inc.id, after={"component": inc.component}, reason="Operator resolved the incident")
    return inc


async def incident_report(s: AsyncSession, inc: OpsIncident) -> dict:
    """SAM-261: the post-incident report, built from the timeline, the alerts and the runbook steps. AGT-33 words it; every figure is here."""
    alerts = (await s.scalars(select(AiopsAlert).where(AiopsAlert.id.in_(inc.alert_ids_json or ["-"])))).all()
    runs = (await s.scalars(select(RunbookRun).where(or_(RunbookRun.incident_id == inc.id, RunbookRun.alert_id.in_(inc.alert_ids_json or ["-"]))).order_by(RunbookRun.created_at))).all()
    return {"title": inc.title, "component": inc.component, "probable_cause": inc.probable_cause, "rails": inc.rails_json, "opened_at": inc.created_at.isoformat(), "timeline": inc.timeline_json,
            "alerts": [{"kind": a.kind, "message": a.message, "severity": a.severity} for a in alerts],
            "steps": [{"runbook": r.runbook_id, "step": r.step_type, "status": r.status, "mode": r.mode, "text": r.params_json.get("text")} for r in runs],
            "counts": {"alerts": len(alerts), "steps_run": sum(1 for r in runs if r.status == "done"), "steps_undone": sum(1 for r in runs if r.status == "reversed")}}
