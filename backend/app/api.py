"""Router registry. Each module exposes `router` objects; every endpoint declares `require(...)` (checked by tests)."""
from __future__ import annotations

import importlib

from fastapi import APIRouter

# (module path, attribute names)
MODULES: list[tuple[str, tuple[str, ...]]] = [
    ("app.auth.router", ("router", "me_router")),
    ("app.domain.meta.router", ("router",)),
    ("app.domain.admin.router", ("router",)),
    ("app.domain.admin.ent_router", ("router", "me_caps")),
    ("app.domain.accounts.router", ("router",)),
    ("app.domain.transactions.router", ("router",)),
    ("app.domain.exports.router", ("router",)),
    ("app.domain.dashboard.router", ("router",)),
    ("app.domain.approvals.router", ("router",)),
    ("app.domain.payees.router", ("router",)),
    ("app.domain.payments.router", ("router",)),
    ("app.domain.payments.templates_router", ("router",)),
    ("app.domain.payments.extra_router", ("router",)),
    ("app.domain.pospay.router", ("router",)),
    ("app.domain.fraud.router", ("router",)),
    ("app.domain.alerts.router", ("router",)),
    ("app.domain.liquidity.router", ("router",)),
    ("app.domain.receivables.router", ("router",)),
    ("app.domain.credit.router", ("router",)),
    ("app.domain.reports.router", ("router",)),
    ("app.domain.help.router", ("router",)),
    ("app.domain.assistant.router", ("router",)),
    ("app.domain.integrations.router", ("router",)),
    ("app.domain.integrations.open_api", ("router",)),
    ("app.domain.messaging.router", ("router",)),
    ("app.domain.fraud.bo_router", ("router",)),
    ("app.domain.fraud.bo_extra", ("router",)),
    ("app.domain.backoffice.clients", ("router",)),
    ("app.domain.backoffice.ops", ("router",)),
    ("app.domain.backoffice.platform", ("router",)),
    ("app.domain.pospay.stops2", ("router",)),
    ("app.domain.pospay.checks2", ("router",)),
    ("app.domain.pospay.ach_rules", ("router",)),
    ("app.domain.payees.recipients2", ("router",)),
    ("app.domain.payments.payments2", ("router",)),
    ("app.domain.payments.profiles2", ("router",)),
    ("app.reports.router", ("router",)),
    ("app.domain.sam.router", ("router",)),
    ("app.domain.sam.research", ("router",)),
    ("app.domain.sam.governance", ("router",)),
    ("app.domain.sam.foundations", ("router",)),
    ("app.domain.sam.onboarding", ("router",)),
    ("app.domain.sam.health", ("router",)),
    ("app.domain.sam.hierarchy", ("router",)),
    ("app.domain.sam.sessions", ("router",)),
    ("app.domain.sam.identity2", ("router",)),
    ("app.domain.sam.support", ("router",)),
    ("app.domain.sam.ops30", ("router",)),
    ("app.domain.sam.alerts2", ("router",)),
    ("app.domain.sam.pricing31", ("router",)),
    ("app.domain.sam.approvalpol31", ("router",)),
    ("app.domain.sam.engage32", ("router",)),
    ("app.domain.sam.analytics32", ("router",)),
    ("app.domain.sam.gov33", ("router",)),
    ("app.domain.sam.govdata33", ("router",)),
    ("app.domain.sam.changerisk34", ("router",)),
    ("app.domain.sam.evidence34", ("router",)),
    ("app.domain.agents.router", ("router",)),
    ("app.reports.subscriptions", ("router",)),
    ("app.domain.payments.addenda2", ("router",)),
    ("app.domain.misc18", ("router",)),
    ("app.domain.payments.templates2", ("router",)),
    ("app.domain.pospay.issues2", ("router",)),
    ("app.domain.payments.transfers2", ("router",)),
    ("app.ai.router", ("router",)),
    ("app.cash.router", ("router",)),
    ("app.domain.fileops.router", ("router", "cc_router")),
    ("app.domain.fileops.workflow_router", ("router",)),
    ("app.domain.fileops.special_router", ("router",)),
    ("app.domain.fileops.purge_router", ("router",)),
    ("app.dev.router", ("router",)),
]


def all_routers() -> list[APIRouter]:
    out: list[APIRouter] = []
    for mod, attrs in MODULES:
        try:
            m = importlib.import_module(mod)
        except ModuleNotFoundError as e:
            if e.name and mod.startswith(e.name):
                continue  # module not built yet (phased delivery)
            raise
        for a in attrs:
            out.append(getattr(m, a))
    return out
