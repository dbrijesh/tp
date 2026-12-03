"""Simulator control panel API (SPEC 10): trigger scenarios on demand. Mounted under /dev when ENV=dev.
Modules register scenarios with `register_scenario` as they are built."""
from __future__ import annotations

from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.clock import clock
from app.core.db import get_db
from app.core.events import manager
from app.models.accounts import Account
from app.simulators import core_banking
from app.simulators.fx import rates

router = APIRouter(prefix="/simulator", tags=["dev-simulator"])
ScenarioFn = Callable[[AsyncSession, dict], Awaitable[dict]]
SCENARIOS: dict[str, tuple[str, str, ScenarioFn]] = {}  # key -> (group, label, fn)


def register_scenario(key: str, group: str, label: str, fn: ScenarioFn) -> None:
    SCENARIOS[key] = (group, label, fn)


async def _tick(s: AsyncSession, p: dict) -> dict:
    n = await core_banking.tick(s, int(p.get("count", 6)))
    return {"posted": n}


async def _eod(s: AsyncSession, p: dict) -> dict:
    return await core_banking.end_of_day(s)


async def _advance(s: AsyncSession, p: dict) -> dict:
    return await core_banking.advance_one_business_day(s)


async def _inbound_wire(s: AsyncSession, p: dict) -> dict:
    from decimal import Decimal

    from app.models.identity import Company

    co = await s.scalar(select(Company).where(Company.short_code == p.get("company", "northwind")))
    ids = [c.id for c in (await s.scalars(select(Company).where(Company.id == co.id))).all()]
    from app.core.deps import _hierarchy_ids

    ids = await _hierarchy_ids(s, co.id)
    acct = await s.scalar(select(Account).where(Account.company_id.in_(ids), Account.account_subtype.in_(("operating", "concentration_master")), Account.status == "open",
                                                Account.currency == "USD").order_by(Account.nickname).limit(1))
    t = await core_banking.generate_activity(s, acct, "wire_in", Decimal(str(p.get("amount", 1_250_000))) / 4)
    return {"transaction_id": t.id, "account": acct.nickname, "amount": str(t.amount)}


async def _fx_tick(s: AsyncSession, p: dict) -> dict:
    rates.tick()
    return {"rates": {k: round(v, 5) for k, v in rates.mid.items()}}


register_scenario("tick", "Core banking", "Post intraday activity now", _tick)
register_scenario("eod", "Core banking", "Run end of day", _eod)
register_scenario("advance_day", "Core banking", "Advance clock by one business day (runs EOD)", _advance)
register_scenario("inbound_wire", "Core banking", "Send an inbound wire (default $1.25M)", _inbound_wire)
register_scenario("fx_tick", "FX", "Move FX rates one step", _fx_tick)


def _load_scenario_modules() -> None:
    """Scenario modules register themselves on import (added phase by phase)."""
    import importlib

    for name in ("scenarios_payments", "scenarios_ops", "scenarios_fraud", "scenarios_fraud2", "scenarios_misc"):
        try:
            importlib.import_module(f"app.simulators.{name}")
        except ModuleNotFoundError as e:
            if not (e.name and f"app.simulators.{name}".startswith(e.name)):
                raise


class RunIn(BaseModel):
    scenario: str
    params: dict = {}


@router.get("")
async def panel():
    _load_scenario_modules()
    groups: dict[str, list] = {}
    for k, (g, label, _f) in SCENARIOS.items():
        groups.setdefault(g, []).append({"key": k, "label": label})
    return {"clock": {"now": clock.now().isoformat(), "bank_time": clock.bank_now().isoformat(), "business_date": clock.today().isoformat()},
            "groups": [{"name": g, "scenarios": v} for g, v in groups.items()], "fx": {k: round(v, 5) for k, v in rates.mid.items()},
            "ws_connections": manager.count, "server_time": datetime.now(UTC).isoformat()}


@router.post("/run")
async def run(body: RunIn, db: AsyncSession = Depends(get_db, scope="function")) -> dict[str, Any]:
    _load_scenario_modules()
    if body.scenario not in SCENARIOS:
        return {"error": f"unknown scenario {body.scenario}"}
    result = await SCENARIOS[body.scenario][2](db, body.params)
    return {"scenario": body.scenario, "result": result}


class ClockIn(BaseModel):
    action: str
    hours: float = 0


@router.post("/clock")
async def clock_ctl(body: ClockIn):
    if body.action == "advance_hours":
        clock.advance(hours=body.hours)
    elif body.action == "reset":
        clock.reset()
    return {"now": clock.now().isoformat(), "business_date": clock.today().isoformat()}
