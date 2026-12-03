"""Idempotent startup work for the enhancement pack: validate catalogues (fail fast with a clear message) and seed catalogue rows into SQLite.
Called from the app lifespan and from the test harness. Each module appends its step here."""
from __future__ import annotations

import logging

from app.core.db import write_session

log = logging.getLogger("etreasury.bootstrap")


async def bootstrap_enhancements() -> dict:
    from app.entitlements import admin as eadm
    from app.entitlements import engine
    from app.fileops import registry

    out: dict = {}
    out["permissions"] = len(engine.permission_tree())  # raises with a clear message if permissions.yaml is invalid
    out["catalogue"] = registry.validate_all()
    from app.reports import runner as report_runner
    from app.semantic import engine as semantic

    bad = semantic.validate_catalogue() + report_runner.validate_catalogue()
    if bad:
        raise RuntimeError("Report catalogue is invalid: " + "; ".join(bad[:10]))
    out["reports"] = len(report_runner.catalog())
    import app.agents.impl  # noqa: F401  (registers the agent handlers and proposal kinds)
    from app.agents import platform as agent_platform

    bad = agent_platform.validate_registry()
    if bad:
        raise RuntimeError("Agent registry is invalid: " + "; ".join(bad[:10]))
    out["agents"] = len(agent_platform.registry())
    async with write_session() as s:
        out["sod_rules"] = await eadm.seed_sod_rules(s)
        out["fileops"] = await registry.seed(s)
        from app.fileops import workflows

        out["workflows"] = await workflows.seed(s)
        from app.fileops import special

        out["special_reports"] = await special.seed(s)
        out["alert_types"] = await ensure_alert_types(s)
        from app.events import bootstrap as bank_admin

        out["bank_admin"] = await bank_admin.run(s)
        for name in ("app.sam.seed", "app.agents.seed", "app.reports.seed"):
            try:
                mod = __import__(name, fromlist=["seed"])
            except ModuleNotFoundError as e:
                if e.name and name.startswith(e.name):
                    continue
                raise
            out[name.split(".")[1]] = await mod.seed(s)
    log.info("enhancement catalogues ready: %s", out)
    return out


async def ensure_alert_types(s) -> int:  # noqa: ANN001
    """Alert types added after the first seed (enhancement pack) are inserted on startup; existing rows are left alone."""
    from sqlalchemy import select

    from app.domain.alerts.catalog import ALERT_TYPES
    from app.models.comms import AlertType

    have = set((await s.scalars(select(AlertType.code))).all())
    new = [a for a in ALERT_TYPES if a["code"] not in have]
    for a in new:
        s.add(AlertType(**a))
    return len(new)
