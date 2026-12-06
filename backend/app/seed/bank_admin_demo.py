"""Demo data for the bank admin portal (phases 26 to 34). Run after the normal seed and migrations: `python -m app.seed.bank_admin_demo`.
It drives the real API as the two demo staff users, so every row is made by the same code a person would use (audit entries, events and approvals included).
Each step is safe to repeat: it checks first, and a step that fails is reported and skipped."""
from __future__ import annotations

import asyncio
import sys
from datetime import date, timedelta

from app.core.types import utcnow

import httpx
import pyotp
from sqlalchemy import func, select

from app.core import security
from app.core.db import read_session

OK, BAD = [], []


async def staff(c: httpx.AsyncClient, login_id: str) -> dict:
    r = await c.post("/auth/bo/login", json={"company_id": None, "login_id": login_id, "password": "Demo!2026pass", "fp": f"seed-{login_id}"})
    d = r.json()
    if "access_token" in d:
        return {"Authorization": f"Bearer {d['access_token']}"}
    code = pyotp.TOTP(security.deterministic_totp_secret(f"bank:{login_id}")).now()
    r = await c.post("/auth/mfa/verify", json={"mfa_token": d["mfa_token"], "code": code})
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


async def count(model) -> int:  # noqa: ANN001
    async with read_session() as s:
        return int(await s.scalar(select(func.count()).select_from(model)) or 0)


TXN_CODES = [  # host code, master type, BAI2 code, ISO bank transaction code, groups
    ("H100", "ACH credit received", "165", "PMNT-RCDT-ESCT", ["credits", "ach"]),
    ("H101", "ACH debit paid", "455", "PMNT-IDDT-ESDD", ["debits", "ach"]),
    ("H110", "Payroll credit", "142", "PMNT-ICDT-SALA", ["credits", "payroll", "ach"]),
    ("H120", "Domestic wire in", "195", "PMNT-RCDT-DMCT", ["credits", "wires"]),
    ("H121", "Domestic wire out", "495", "PMNT-ICDT-DMCT", ["debits", "wires"]),
    ("H130", "International wire in", "195", "PMNT-RCDT-XBCT", ["credits", "wires"]),
    ("H131", "International wire out", "495", "PMNT-ICDT-XBCT", ["debits", "wires"]),
    ("H140", "Check paid", "475", "PMNT-ICHQ-CCHQ", ["debits", "checks"]),
    ("H141", "Check deposited", "175", "PMNT-RCHQ-CCHQ", ["credits", "checks"]),
    ("H150", "Book transfer in", "275", "PMNT-RCDT-BOOK", ["credits", "transfers"]),
    ("H151", "Book transfer out", "575", "PMNT-ICDT-BOOK", ["debits", "transfers"]),
    ("H160", "Instant payment in", "165", "PMNT-RCDT-ESCT", ["credits", "instant"]),
    ("H161", "Instant payment out", "495", "PMNT-ICDT-ESCT", ["debits", "instant"]),
    ("H170", "Lockbox deposit", "108", "PMNT-RCHQ-ACCT", ["credits", "lockbox", "checks"]),
    ("H180", "Sweep in", "275", "PMNT-RCDT-INTR", ["credits", "sweeps"]),
    ("H181", "Sweep out", "575", "PMNT-ICDT-INTR", ["debits", "sweeps"]),
    ("H190", "Bank fee", "698", "ACMT-MDOP-CHRG", ["debits", "fees"]),
    ("H191", "Interest paid", "301", "ACMT-MCOP-INTR", ["credits", "interest"]),
]


async def seed_txn_codes() -> None:
    from app.core.db import write_session
    from app.core.types import uuid7
    from app.models.sam import TxnCodeMap

    async with write_session() as s:
        have = set((await s.scalars(select(TxnCodeMap.host_code))).all())
        new = [TxnCodeMap(id=uuid7(), host_code=h, master_type=m, bai2_code=b, iso_code=i, groups_json=sorted(g), split_by_context=False) for h, m, b, i, g in TXN_CODES if h not in have]
        s.add_all(new)
    OK.append(f"txn codes: {len(new)} added")


class Seeder:
    def __init__(self, c: httpx.AsyncClient, a: dict, b: dict):
        self.c, self.a, self.b = c, a, b

    async def call(self, name: str, method: str, path: str, who: dict | None = None, **kw):  # noqa: ANN003, ANN201
        r = await self.c.request(method, path, headers=who or self.a, **kw)
        (OK if r.status_code < 300 else BAD).append(f"{name}: {r.status_code}" + ("" if r.status_code < 300 else " " + r.text[:160]))
        try:
            return r.json() if r.status_code < 300 else None
        except Exception:  # noqa: BLE001
            return None


async def run() -> None:
    from app.core.bootstrap import bootstrap_enhancements
    from app.core.calendars import calendars
    from app.core.events import bus
    from app.main import app
    from app.models.identity import Company, User

    bus.start()
    async with read_session() as s:
        await calendars.load(s)
    await bootstrap_enhancements()
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://seed/api/v1", timeout=120) as c:
        a, b = await staff(c, "platform1"), await staff(c, "platform2")
        S = Seeder(c, a, b)
        async with read_session() as s:
            cos = (await s.scalars(select(Company).where(Company.status == "active").order_by(Company.created_at))).all()
            ids = [x.id for x in cos]
            users = {x.company_id: x.id for x in (await s.scalars(select(User).where(User.user_type == "client", User.status == "active").order_by(User.created_at))).all()}
        from app.models.gov33 import FlagState, PrivacyRequest, RetentionRun
        from app.models.gov34 import ChangeRisk, CopilotPlan, EvidencePack
        from app.models.bank_admin import AuditSeal
        from app.models.onboarding import OnboardingCase

        # ---- client health and next best product (phase 27)
        await S.call("health refresh", "POST", "/sam/health/refresh", json={})
        for cid in ids[:6]:
            await S.call("health company", "POST", "/sam/health/refresh", json={"company_id": cid})

        # ---- onboarding pipeline
        if await count(OnboardingCase) < 4:
            apps = [("Brightside Bakery LLC", "123456781", "retail", "DE"), ("Harbor Freight Logistics Inc", "123456782", "professional_services", "TX"), ("Summit Dental Group PLLC", "123456783", "healthcare", "CO"),
                    ("Cedar Ridge Builders Corp", "123456784", "manufacturing", "OR")]
            for nm, ein, ind, st in apps:
                body = {"legal_name": nm, "ein": ein, "entity_type": "llc", "state": st, "address": "1 Main St", "industry": ind, "contact_name": "Jo Baker", "contact_email": "owner@" + nm.split()[0].lower() + ".example",
                        "contact_phone": "5555550100", "products": ["ach", "wires"], "monthly_volumes": {"ach": 800000, "wires": 400000}}
                case = await S.call("onboarding case", "POST", "/sam/onboarding/cases", json=body)
                if case:
                    await S.call("kyb run", "POST", f"/sam/onboarding/cases/{case['id']}/kyb/run", json={})

        # ---- hierarchy
        if ids:
            root = await S.call("hierarchy root", "POST", "/sam/hierarchy/nodes", json={"name": "Northwind Holdings", "type": "parent", "parent_id": None})
            if root:
                for nm, t in (("Northwind West", "subsidiary"), ("Northwind East", "subsidiary")):
                    n = await S.call("hierarchy node", "POST", "/sam/hierarchy/nodes", json={"name": nm, "type": t, "parent_id": root.get("id")})

        # ---- sessions and access
        await S.call("access scan", "POST", "/sam/access/scan")
        await S.call("elevation", "POST", "/sam/access/elevations", who=b, json={"role": "fraud", "minutes": 30, "reason": "Customer cannot see sessions", "case_no": "CASE-100", "company_id": "any"})
        if ids:
            await S.call("support review", "POST", "/sam/support/reviews", json={"company_id": ids[0]})

        # ---- calendar, extensions
        await S.call("cutoff extension", "POST", "/sam/calendar/extensions", json={"rail": "wire_domestic", "minutes": 15, "reason": "Client asked to hold the cut-off open"})
        await S.call("cutoff extension 2", "POST", "/sam/calendar/extensions", json={"rail": "ach", "minutes": 20, "reason": "Late payroll file"})

        # ---- operations and incidents
        await S.call("fault", "POST", "/sam/aiops/faults", json={"kind": "drop_acks", "rail": "ach_credit"})
        await S.call("detect", "POST", "/sam/aiops/detect")

        # ---- pricing
        await S.call("usage rebuild", "POST", "/sam/pricing/usage/rebuild")

        # ---- engagement: audiences and a campaign
        aud = await S.call("audience", "POST", "/sam/audiences", json={"name": "Password-only users", "audience": {"rules": {"fact": "authenticator", "op": "eq", "value": "password"}}})
        await S.call("engage run", "POST", "/sam/engage/run")

        # ---- analytics sandbox
        await S.call("sandbox query", "POST", "/sam/sandbox/query", json={"sql": "SELECT segment, COUNT(*) AS companies FROM sbx_companies GROUP BY segment", "reason": "Segment mix for the quarterly review"})
        await S.call("sandbox saved", "POST", "/sam/sandbox/saved", json={"name": "Clients by segment", "sql": "SELECT segment, COUNT(*) AS companies FROM sbx_companies GROUP BY segment"})

        # ---- flags, retention, privacy (phase 33)
        if await count(FlagState) == 0:
            await S.call("rollout", "POST", "/sam/flags/new_cash_studio_layout/rollout/start", json={})
        await S.call("flag advance", "POST", "/sam/flags/rollouts/advance")
        if await count(RetentionRun) == 0:
            await S.call("retention dry run", "POST", "/sam/retention/runs", json={"mode": "dry"})
        await S.call("retention hold", "POST", "/sam/retention/holds", json={"scope_type": "data_class", "scope_id": "session_log", "reason": "Open investigation", "requester": "General counsel", "review_date": (date.today() + timedelta(days=90)).isoformat()})
        if await count(PrivacyRequest) == 0 and ids:
            for kind in ("access", "correction"):
                await S.call("privacy request", "POST", "/sam/privacy", json={"kind": kind, "subject_type": "user", "subject_ref": "treasurer1"})


        # ---- config versions through maker and checker (phase 26)
        from app.models.bank_admin import ConfigVersion

        if await count(ConfigVersion) == 0:
            for key, val in (("login.timeout_low_risk_minutes", 420), ("login.timeout_high_risk_minutes", 25)):
                v = await S.call("param propose", "POST", f"/sam/params33/{key}", json={"value": val, "comment": "Tighten session length after the quarterly review"})
                if v:
                    n = v["version"]
                    await S.call("param submit", "POST", f"/sam/config/param/{key}/{n}/submit")
                    await S.call("param approve", "POST", f"/sam/config/param/{key}/{n}/approve", who=b, json={"reason": "Agreed in the security review"})
                    await S.call("param activate", "POST", f"/sam/config/param/{key}/{n}/activate", who=b, json={})
            await S.call("param pending", "POST", "/sam/params33/links.academy", json={"value": "https://academy.example.com/treasury", "comment": "New academy link"})

        # ---- host transaction codes (SAM-76): reference data, so it is added directly; later edits go through two approvers
        await seed_txn_codes()

        # ---- pricing plans for companies
        from app.models.pricing31 import CompanyPlan

        if await count(CompanyPlan) == 0:
            for i, cid in enumerate(ids[:6]):
                await S.call("company plan", "POST", f"/sam/pricing/companies/{cid}/plan", json={"plan": ("growth", "premium", "essentials")[i % 3]})

        # ---- campaigns
        from app.models.engage32 import Campaign

        if await count(Campaign) == 0 and ids:
            uid = users.get(ids[0])
            for nm, purpose in (("Security reminder", "service_notice"), ("New cash studio", "product_offer")):
                body = {"name": nm, "purpose": purpose, "channels": ["inbox"], "content": {"inbox": {"title": "Hello {{user.first_name}}", "body": "A note for {{company.name}}."}},
                        "audience": {"rules": {"fact": "user_id", "op": "eq", "value": uid}}, "freq": {"per_day": 5, "total": 5}, "start_at": (utcnow() - timedelta(hours=1)).isoformat()}
                camp = await S.call("campaign", "POST", "/sam/campaigns", json=body)
                if camp and purpose == "service_notice":
                    await S.call("campaign submit", "POST", f"/sam/campaigns/{camp['id']}/submit")
                    await S.call("campaign approve", "POST", f"/sam/campaigns/{camp['id']}/decision", who=b, json={"approve": True, "note": "Clear and plain"})
            await S.call("engage run 2", "POST", "/sam/engage/run")

        # ---- copilot questions
        for q in ("Why can't this user release a wire?", "What changed on this company in the last week?"):
            await S.call("copilot ask", "POST", "/agents/AGT-28/run", json={"text": q, "context": {"company_id": ids[0] if ids else None}})
        await S.call("support ask", "POST", "/agents/AGT-29/run", json={"text": "Explain why a client cannot approve a payment", "context": {}})

        # ---- alerts, last, so the events above are delivered
        await S.call("alerts process", "POST", "/sam/alerts/process")

        # ---- change risk, fraud link, evidence, copilot plans (phase 34)
        if await count(ChangeRisk) == 0 and ids:
            cid = ids[0]
            uid = users.get(cid)
            for ct in ("user_added", "payee_added", "limit_increase", "contact_changed"):
                await S.call("observe " + ct, "POST", "/sam/change-risk/observe", json={"company_id": cid, "actor_id": uid, "change_type": ct})
            if len(ids) > 1:  # a second company shows a held change with a callback to make
                for ct in ("auth_reset", "contact_changed", "payment_release"):
                    await S.call("observe " + ct, "POST", "/sam/change-risk/observe", json={"company_id": ids[1], "actor_id": users.get(ids[1]), "change_type": ct})
            await S.call("fraud signal", "POST", "/sam/change-risk/signals", json={"kind": "raise_approvals", "company_id": ids[-1], "days": 5, "reason": "Fraud module saw a spike in new payees"})
        await S.call("control tests", "POST", "/sam/evidence/tests/run")
        if await count(AuditSeal) == 0:
            await S.call("audit seal", "POST", "/sam/evidence/seal")
        if await count(EvidencePack) == 0:
            await S.call("evidence pack", "POST", "/sam/evidence/packs", json={"framework": "soc2", "date_from": (date.today() - timedelta(days=90)).isoformat(), "date_to": date.today().isoformat()})
        if await count(CopilotPlan) == 0:
            await S.call("copilot plan", "POST", "/sam/copilot/plans", json={"text": "Extend the ACH cut-off by 30 minutes"})
    print(f"{len(OK)} steps ok, {len(BAD)} failed")
    for x in BAD:
        print("  FAILED", x)


if __name__ == "__main__":
    asyncio.run(run())
    sys.exit(0)
