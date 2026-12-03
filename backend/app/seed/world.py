"""Seed the demo world: companies, legal entities, users, roles, MFA, services, limits, approval rules, alert subscriptions."""
from __future__ import annotations

import random
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core import security
from app.core.types import utcnow, uuid7
from app.domain.alerts.catalog import ALERT_TYPES
from app.entitlements import catalog as C
from app.models.comms import AlertSubscription, ContactPoint
from app.models.entitlements import CompanyService, LimitDef, Role, RolePermission, UserRole
from app.models.identity import Company, LegalEntity, MfaFactor, User, UserCompanyAccess
from app.models.ops import ApprovalRule
from app.models.sam import Personnel

DEMO_PASSWORD = "Demo!2026pass"
_PW_HASH: str | None = None


def pw_hash() -> str:
    global _PW_HASH
    if _PW_HASH is None:
        _PW_HASH = security.hash_password(DEMO_PASSWORD)  # same demo password for every seeded user; hash once
    return _PW_HASH


ALL_SERVICES = [c for c, _, _ in C.SERVICES]

COMPANIES = [
    # key, name, short_code, segment, tier, parent_key, services
    ("northwind", "Northwind Holdings", "northwind", "corporate", "premier", None, ALL_SERVICES),
    ("northwind-mfg", "Northwind Manufacturing", "northwind-mfg", "corporate", "premier", "northwind", ALL_SERVICES),
    ("northwind-log", "Northwind Logistics", "northwind-log", "corporate", "premier", "northwind", ALL_SERVICES),
    ("northwind-retail", "Northwind Retail", "northwind-retail", "corporate", "premier", "northwind", ALL_SERVICES),
    ("greenfield", "Greenfield Logistics", "greenfield", "mid_market", "preferred", None,
     ["info_reporting", "transfers", "ach", "wires_domestic", "wires_intl", "instant", "check_services", "fx", "payees", "positive_pay", "ach_positive_pay",
      "stop_payments", "liquidity", "cards", "reports", "files", "alerts", "messaging", "fraud_view", "admin", "assistant", "dashboard", "academy", "loans", "open_api"]),
    ("harbor", "Harbor Health Partners", "harbor", "healthcare", "preferred", None,
     ["info_reporting", "transfers", "ach", "wires_domestic", "instant", "check_services", "payees", "positive_pay", "stop_payments", "lockbox", "rdc",
      "virtual_accounts", "receivables", "reports", "files", "alerts", "messaging", "fraud_view", "admin", "assistant", "dashboard", "academy", "liquidity"]),
    ("maple", "Maple Street Bakery", "maple", "small_business", "standard", None,
     ["info_reporting", "transfers", "ach", "wires_domestic", "check_services", "payees", "stop_payments", "reports", "alerts", "messaging",
      "fraud_view", "admin", "assistant", "dashboard", "academy"]),
    ("riverton", "City of Riverton", "riverton", "public", "standard", None,
     ["info_reporting", "transfers", "ach", "tax_payments", "child_support", "wires_domestic", "check_services", "payees", "positive_pay", "ach_positive_pay",
      "stop_payments", "liquidity", "loans", "reports", "files", "alerts", "messaging", "fraud_view", "admin", "assistant", "dashboard", "academy"]),
]

ENTITIES = {
    "northwind": [("Northwind Holdings Inc", "US", "Wilmington, DE"), ("Northwind Treasury Services LLC", "US", "Chicago, IL")],
    "northwind-mfg": [("Northwind Manufacturing Inc", "US", "Detroit, MI"), ("Northwind Manufacturing GmbH", "DE", "Stuttgart"),
                      ("Northwind Manufacturing India Pvt Ltd", "IN", "Pune")],
    "northwind-log": [("Northwind Logistics LLC", "US", "Memphis, TN"), ("Northwind Logistics UK Ltd", "GB", "Birmingham")],
    "northwind-retail": [("Northwind Retail Inc", "US", "Atlanta, GA"), ("Northwind Retail Singapore Pte Ltd", "SG", "Singapore")],
    "greenfield": [("Greenfield Logistics Inc", "US", "Columbus, OH")],
    "harbor": [("Harbor Health Partners LLC", "US", "Boston, MA"), ("Harbor Imaging Center LLC", "US", "Boston, MA")],
    "maple": [("Maple Street Bakery LLC", "US", "Portland, OR")],
    "riverton": [("City of Riverton", "US", "Riverton, UT"), ("Riverton Water Authority", "US", "Riverton, UT")],
}

# role name -> [(login, display name)]
STD_USERS = {
    "Company Administrator": [("admin1", "Avery Quinn"), ("admin2", "Blake Rowan")],
    "Treasury Manager": [("treasurer1", "Taylor Morgan")],
    "Payment Initiator": [("init1", "Jordan Lee"), ("init2", "Casey Brooks")],
    "Payment Approver": [("appr1", "Riley Chen"), ("appr2", "Morgan Patel")],
    "Payment Releaser": [("rel1", "Devon Hart")],
    "Viewer / Information Reporting only": [("viewer1", "Sam Ellis")],
    "Positive Pay Decisioner": [("pospay1", "Jamie Cruz")],
    "Receivables Clerk": [("rec1", "Alex Nguyen")],
    "Auditor": [("audit1", "Robin Shaw")],
    "Card Administrator": [("card1", "Drew Walker")],
}
NORTHWIND_EXTRA = [("Payment Initiator", f"init{i}", n) for i, n in enumerate(
    ["Parker Stone", "Hayden Cole", "Quinn Ross", "Rowan Blake", "Sage Murphy", "Emery Diaz"], start=3)] + \
    [("Payment Approver", f"appr{i}", n) for i, n in enumerate(["Skyler Fox", "Reese Kim", "Finley Ward", "Dakota Price"], start=3)] + \
    [("Viewer / Information Reporting only", f"viewer{i}", n) for i, n in enumerate(["Cameron Hale", "Logan Reid", "Peyton Gray"], start=2)] + \
    [("Treasury Manager", f"treasurer{i}", n) for i, n in enumerate(["Marley Cooper", "Jules Bennett"], start=2)] + \
    [("Positive Pay Decisioner", "pospay2", "Kai Foster"), ("Receivables Clerk", "rec2", "Noel Hayes"), ("Payment Releaser", "rel2", "Ellis Grant"),
     ("Company Administrator", "admin3", "Frankie Doyle")]

STAFF = [("ops1", "Olivia Marsh", "ops"), ("fraud1", "Felix Navarro", "fraud"), ("comp1", "Carmen Ibarra", "compliance"),
         ("spec1", "Sasha Lindqvist", "specialist"), ("content1", "Cleo Marin", "content"), ("platform1", "Pat Okafor", "platform_admin"), ("platform2", "Pia Danvers", "platform_admin"), ("res1", "Rae Sutton", "account_researcher"),
         ("aud1", "Avery Quill", "auditor"),
         ("fileops1", "Frankie Osei", "fileops_config"), ("fileops2", "Fern Adeyemi", "fileops_approver"), ("sup1", "Sam Whitfield", "ops_supervisor")]


def _limits(tier: str) -> dict:
    scale = {"premier": 5, "preferred": 1.5, "standard": 0.4}[tier]
    return {"ach_credit": int(1_000_000 * scale), "ach_debit": int(500_000 * scale), "wire_domestic": int(2_000_000 * scale),
            "wire_intl": int(1_000_000 * scale), "instant": int(100_000 * scale), "book": int(20_000_000 * scale)}


def settings_for(key: str) -> dict:
    base = {"dual_administration": True, "initiator_cannot_approve": True, "payee_cool_off_hours": 24, "default_pospay_decision": "return",
            "pospay_cutoff": "14:00", "allowed_mfa_methods": ["totp", "webauthn", "hw_token"], "allow_email_otp_fallback": False,
            "allow_multiple_sessions": False, "ip_allow_list": [], "mandatory_alerts": ["sec.new_device", "pay.returned", "pay.held_fraud"],
            "fiscal_year_start_month": 1, "step_up_threshold": 10000, "separate_release": False, "prefunding_rails": ["wire_domestic", "wire_intl"],
            "stale_check_days": 180, "ach_exposure_limit": 5_000_000, "data_retention_display_years": 7, "intl_callback_threshold": 250000,
            "fx_watchlist": ["EUR/USD", "GBP/USD", "USD/INR", "USD/JPY", "USD/SGD"], "teller_pospay": True}
    if key == "maple":
        base.update({"dual_administration": False, "step_up_threshold": 5000, "initiator_cannot_approve": False})
    if key == "riverton":
        base.update({"default_pospay_decision": "pay", "reverse_pospay": True})
    if key == "harbor":
        base.update({"fiscal_year_start_month": 7})
    if key == "northwind":
        base.update({"separate_release": True})
    return base


def seed_world(s: Session, rng: random.Random, ref: dict) -> dict:
    W: dict = {"companies": {}, "entities": {}, "users": {}, "roles": dict(ref["role_ids"]), "staff": {}, "company_obj": {}}
    now = utcnow()
    # companies
    for key, name, code, seg, tier, parent, services in COMPANIES:
        c = Company(id=uuid7(), bank_id=ref["bank_id"], parent_company_id=W["companies"].get(parent), name=name, short_code=code, segment=seg, tier=tier,
                    status="active", environment="prod", base_currency="USD", settings_json=settings_for(key))
        s.add(c)
        s.flush()
        W["companies"][key] = c.id
        W["company_obj"][key] = c
        for svc in ALL_SERVICES:
            s.add(CompanyService(id=uuid7(), company_id=c.id, service_code=svc, enabled=svc in services))
        for ename, ctry, city in ENTITIES[key]:
            le = LegalEntity(id=uuid7(), company_id=c.id, name=ename, country=ctry, tax_id=f"{rng.randint(10, 99)}-{rng.randint(1000000, 9999999)}",
                             address_json={"line1": f"{rng.randint(1, 900)} Commerce Way", "city": city, "country": ctry})
            s.add(le)
            W["entities"].setdefault(key, []).append(le.id)
        lim = _limits(tier)
        for rail, amt in lim.items():
            s.add(LimitDef(id=uuid7(), company_id=c.id, scope="company", scope_id=None, rail=rail, per_txn=Decimal(amt), daily=Decimal(amt * 3),
                           weekly=Decimal(amt * 10), monthly=Decimal(amt * 30), currency="USD"))
        # SEC-code specific company limit for consumer ACH
        s.add(LimitDef(id=uuid7(), company_id=c.id, scope="company", scope_id=None, rail="ach_credit", sec_code="PPD", per_txn=Decimal(int(lim["ach_credit"] / 2)),
                       daily=Decimal(int(lim["ach_credit"] * 2)), currency="USD"))
    s.flush()
    # custom role for Northwind: CFO / Senior Approver
    cfo_role = Role(id=uuid7(), company_id=W["companies"]["northwind"], name="CFO / Senior Approver", description="Senior approver for high-value payments.",
                    is_system=False, role_type="client")
    s.add(cfo_role)
    s.flush()
    approver_perms = C.SYSTEM_ROLES["Payment Approver"]["perms"]
    for p in approver_perms:
        s.add(RolePermission(role_id=cfo_role.id, permission_code=p))
    W["roles"]["CFO / Senior Approver"] = cfo_role.id

    def add_user(ckey: str, role_names: list[str], login: str, display: str, extra: dict | None = None) -> User:
        cid = W["companies"][ckey]
        fields = dict(id=uuid7(), company_id=cid, user_type="client", login_id=login, display_name=display,
                      email=f"{login}@{ckey.replace('-', '')}.example", mobile=f"+1555{rng.randint(1000000, 9999999)}", status="active",
                      password_hash=pw_hash(), timezone="America/New_York", landing_page="dashboard", security_phrase="Blue heron 42",
                      terms_version="2026.1", first_login_done=True, last_login_at=now)
        if login in ("admin1", "admin2", "owner1"):
            fields["can_grant"] = True  # admin3 deliberately lacks it, to show "cannot grant beyond what you hold"
        fields.update(extra or {})
        u = User(**fields)
        s.add(u)
        s.flush()
        for rn in role_names:
            s.add(UserRole(user_id=u.id, role_id=W["roles"][rn]))
        secret = security.deterministic_totp_secret(f"{ckey}:{login}")
        s.add(MfaFactor(id=uuid7(), user_id=u.id, type="totp", secret_enc=security.encrypt(secret), label="Authenticator app"))
        s.add(MfaFactor(id=uuid7(), user_id=u.id, type="hw_token", secret_enc=security.encrypt(secret), label="Hardware token (simulated)"))
        s.add(ContactPoint(id=uuid7(), user_id=u.id, type="email", value=u.email, verified_at=now))
        s.add(ContactPoint(id=uuid7(), user_id=u.id, type="sms", value=u.mobile, verified_at=now))
        W["users"][(ckey, login)] = u.id
        return u

    for ckey in ("northwind", "greenfield", "harbor", "riverton"):
        for role, users in STD_USERS.items():
            for login, display in users:
                add_user(ckey, [role], login, display)
    # Maple Street: single admin (dual admin off) - the simple path
    add_user("maple", ["Company Administrator", "Treasury Manager"], "owner1", "Maya Lindgren")
    add_user("maple", ["Viewer / Information Reporting only"], "viewer1", "Ben Carter")
    # Northwind extras
    for role, login, display in NORTHWIND_EXTRA:
        add_user("northwind", [role], login, display)
    add_user("northwind", ["CFO / Senior Approver"], "cfo1", "Catherine Vale", {"can_grant": True})
    # subsidiary users (can only see their own company) + cross-company access in hierarchy
    for sub in ("northwind-mfg", "northwind-log", "northwind-retail"):
        for role, login, display in [("Company Administrator", "admin1", "Sub Admin"), ("Treasury Manager", "treasurer1", "Sub Treasurer"),
                                      ("Payment Initiator", "init1", "Sub Initiator"), ("Payment Approver", "appr1", "Sub Approver")]:
            add_user(sub, [role], login, f"{display} ({sub.split('-')[1]})")
    s.add(UserCompanyAccess(user_id=W["users"][("greenfield", "treasurer1")], company_id=W["companies"]["greenfield"]))
    # a pending-activation user to demo the first-login wizard (AUTH-04)
    nh = add_user("northwind", ["Payment Initiator"], "newhire1", "Nico Vargas",
                  {"status": "pending_activation", "first_login_done": False, "must_change_password": True, "security_phrase": None, "terms_version": None})
    nh.activation_token = security.sha256("demo-activation")  # link: /activate?token=demo-activation
    for f in list(s.scalars(select(MfaFactor).where(MfaFactor.user_id == nh.id))):
        s.delete(f)  # enrols MFA during the wizard
    # bank staff
    for login, display, role in STAFF:
        u = User(id=uuid7(), company_id=None, user_type="bank", login_id=login, display_name=display, email=f"{login}@demobank.example", mobile="+15550100000",
                 status="active", password_hash=pw_hash(), staff_role=role, security_phrase="Staff phrase", terms_version="2026.1", first_login_done=True)
        s.add(u)
        s.flush()
        secret = security.deterministic_totp_secret(f"bank:{login}")
        s.add(MfaFactor(id=uuid7(), user_id=u.id, type="totp", secret_enc=security.encrypt(secret), label="Staff token"))
        W["staff"][login] = u.id
        n = len(W["staff"])
        team = {"ops": "ACH Ops", "fraud": "Fraud", "compliance": "Compliance", "specialist": "Client Services", "content": "Client Services", "platform_admin": "Platform", "account_researcher": "Wire Ops", "auditor": "Audit", "fileops_config": "FileOps", "fileops_approver": "FileOps", "ops_supervisor": "Wire Ops"}[role]
        s.add(Personnel(id=uuid7(), employee_id=f"E{1000 + n}", user_id=u.id, name=display, title=role.replace("_", " ").title(), department="Operations" if team in ("ACH Ops", "Wire Ops", "FileOps") else team, team=team, region="East", branch="HQ",
                        manager_employee_id=None if login == "sup1" else "E1012", email=u.email, phone=u.mobile, status="active", start_date="2022-01-10", sso_id=f"{login}@demobank.example",
                        limits_json={"wire_release": 250_000_000_000 if login == "sup1" else 50_000_000_000, "cutoff_extension_minutes": 60 if login == "sup1" else 15}))
    s.flush()
    # user-level limits for initiators (Northwind)
    for (ckey, login), uid in list(W["users"].items()):
        if ckey == "northwind" and login.startswith("init"):
            s.add(LimitDef(id=uuid7(), company_id=W["companies"]["northwind"], scope="user", scope_id=uid, rail="*", per_txn=Decimal(500_000),
                           daily=Decimal(2_000_000), currency="USD"))
    # approval rules (APPR-01/02)
    for ckey, cid in W["companies"].items():
        s.add(ApprovalRule(id=uuid7(), company_id=cid, object_type="payment", name="Default - one approver", priority=1000, conditions_json={},
                           levels_json=[{"name": "Level 1", "k": 1, "roles": ["Payment Approver", "Treasury Manager"], "users": []}], ordered=True, active=True))
        s.add(ApprovalRule(id=uuid7(), company_id=cid, object_type="payee", name="Payee changes - one approver", priority=1000, conditions_json={},
                           levels_json=[{"name": "Level 1", "k": 1, "roles": ["Payment Approver", "Treasury Manager", "Company Administrator"], "users": []}]))
        s.add(ApprovalRule(id=uuid7(), company_id=cid, object_type="template", name="Templates - one approver", priority=1000, conditions_json={},
                           levels_json=[{"name": "Level 1", "k": 1, "roles": ["Payment Approver", "Treasury Manager"], "users": []}]))
    nw = W["companies"]["northwind"]
    cfo = W["users"][("northwind", "cfo1")]
    s.add(ApprovalRule(id=uuid7(), company_id=nw, object_type="payment", name="Wires over $1M to a new payee: Treasury Manager then CFO", priority=10,
                       conditions_json={"rails": ["wire_domestic", "wire_intl"], "amount_min": 1000000, "payee": "new"},
                       levels_json=[{"name": "Treasury Manager", "k": 1, "roles": ["Treasury Manager"], "users": []},
                                    {"name": "CFO", "k": 1, "roles": [], "users": [cfo]}], ordered=True))
    s.add(ApprovalRule(id=uuid7(), company_id=nw, object_type="payment", name="International wires over $250k: two approvers", priority=20,
                       conditions_json={"rails": ["wire_intl"], "amount_min": 250000},
                       levels_json=[{"name": "Approvers", "k": 2, "roles": ["Payment Approver", "Treasury Manager"], "users": []}], ordered=False))
    s.add(ApprovalRule(id=uuid7(), company_id=nw, object_type="payment", name="Any payment over $2M: CFO", priority=30, conditions_json={"amount_min": 2000000},
                       levels_json=[{"name": "Approver", "k": 1, "roles": ["Payment Approver"], "users": []}, {"name": "CFO", "k": 1, "roles": [], "users": [cfo]}]))
    s.add(ApprovalRule(id=uuid7(), company_id=nw, object_type="payment", name="Payroll ACH: one approver, separate release", priority=40,
                       conditions_json={"payment_types": ["payroll"]}, levels_json=[{"name": "Level 1", "k": 1, "roles": ["Payment Approver"], "users": []}],
                       separate_release=True))
    # Greenfield: fixed two approvals over 100k
    gf = W["companies"]["greenfield"]
    s.add(ApprovalRule(id=uuid7(), company_id=gf, object_type="payment", name="Over $100k: two approvals", priority=10, conditions_json={"amount_min": 100000},
                       levels_json=[{"name": "Approvers", "k": 2, "roles": ["Payment Approver", "Treasury Manager"], "users": []}], ordered=False))
    # Maple Street: no approvals needed (single admin)
    mp = W["companies"]["maple"]
    s.add(ApprovalRule(id=uuid7(), company_id=mp, object_type="payment", name="Owner payments need no approval", priority=1, conditions_json={}, levels_json=[]))
    s.flush()
    # alert subscriptions: sensible defaults for every user, with SMS for approvers and positive pay decisioners
    all_users = list(s.scalars(select(User).where(User.user_type == "client")))
    roles_by_user: dict[str, list[str]] = {}
    for ur in s.execute(select(UserRole.user_id, Role.name).join(Role, Role.id == UserRole.role_id)).all():
        roles_by_user.setdefault(ur[0], []).append(ur[1])
    mand = {a["code"] for a in ALERT_TYPES if a["mandatory"]}
    for u in all_users:
        rs = roles_by_user.get(u.id, [])
        for a in ALERT_TYPES:
            code = a["code"]
            want = code in mand or code in ("msg.new", "msg.request_status", "bulletin.new", "stmt.available", "pay.returned", "pay.held_fraud", "report.ready", "file.rejected")
            ch = ["in_app"]
            if code in mand or a["severity"] == "critical":
                ch = ["in_app", "email"]
            if "Payment Approver" in rs or "CFO / Senior Approver" in rs or "Treasury Manager" in rs:
                if code in ("pay.needs_approval", "pay.cutoff_unapproved"):
                    want, ch = True, ["in_app", "email", "sms"]
            if "Payment Initiator" in rs and code in ("pay.rejected", "pay.format_rejected", "pay.completed", "pay.returned", "pay.released"):
                want, ch = True, ["in_app", "email"]
            if "Positive Pay Decisioner" in rs and code in ("pp.exceptions", "pp.deadline", "pp.default_applied", "ach.blocked"):
                want, ch = True, ["in_app", "email", "sms"]
            if "Company Administrator" in rs and code in ("admin.change_pending", "sec.admin_action", "sec.entitlements_changed", "sec.user_added"):
                want, ch = True, ["in_app", "email"]
            if "Treasury Manager" in rs and code in ("bal.overdraft", "txn.credit_over", "txn.debit_over", "liq.sweep_executed", "liq.forecast_variance"):
                want = True
                if code == "txn.credit_over":
                    ch = ["in_app", "email"]
            if "Receivables Clerk" in rs and code in ("txn.returned_deposit", "file.received"):
                want = True
            if "Card Administrator" in rs and code in ("card.txn_over", "card.declined"):
                want = True
            if want and u.company_id:
                params = {}
                if code in ("txn.credit_over", "txn.debit_over", "card.txn_over"):
                    params = {"min_amount": 250000 if "txn" in code else 5000}
                if code == "pp.deadline":
                    params = {"minutes": 60}
                s.add(AlertSubscription(id=uuid7(), user_id=u.id, company_id=u.company_id, alert_type_code=code, params_json=params, channels_json=ch,
                                        mandatory=code in mand))
    s.flush()
    return W
