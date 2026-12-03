"""Enterprise hierarchy logic (SAM-176..187): the tree, inheritance with bounds, change previews, close-down cleanup with a certificate, dormancy and CSV import."""
from __future__ import annotations

import csv
import hashlib
import io
import json
from datetime import timedelta

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import audit
from app.core.errors import AppError
from app.core.types import utcnow, uuid7
from app.models.hierarchy import HierarchyChange, HierarchyNode, HierarchySetting
from app.models.identity import Company, LoginEvent, User, UserSession
from app.models.ops import Delegation
from app.models.payments import Payee, Payment, PaymentTemplate, RecurringSeries, TemplateGroup
from app.models.platform import ApiClient, WebhookSubscription

NODE_TYPES = ("parent", "subsidiary", "location")
MODES = ("free", "tighten", "loosen", "locked")
OPEN_PAYMENT = ("PENDING_APPROVAL", "APPROVED", "PENDING_RELEASE", "SCHEDULED", "DRAFT")


# ---- the tree -----------------------------------------------------------------------------------------------------------------------------
async def sync_from_companies(s: AsyncSession) -> int:
    """Build nodes for companies that have none: a holding becomes a parent and each member a subsidiary under it. Safe to run again."""
    have = {n.company_id for n in (await s.scalars(select(HierarchyNode).where(HierarchyNode.company_id.is_not(None)))).all()}
    cos = (await s.scalars(select(Company).order_by(Company.name))).all()
    by_co: dict[str, str] = {n.company_id: n.id for n in (await s.scalars(select(HierarchyNode).where(HierarchyNode.company_id.is_not(None)))).all()}
    holdings = {c.holding_company_id for c in cos if c.holding_company_id}
    made = 0
    for c in cos:  # holdings first so members can point at them
        if c.id in have or c.id not in holdings:
            continue
        n = HierarchyNode(id=uuid7(), node_type="parent", name=c.name, company_id=c.id)
        s.add(n)
        by_co[c.id] = n.id
        made += 1
    for c in cos:
        if c.id in have or c.id in by_co:
            continue
        parent = c.holding_company_id or c.parent_company_id
        s.add(HierarchyNode(id=uuid7(), node_type="subsidiary", name=c.name, company_id=c.id, parent_id=by_co.get(parent) if parent else None))
        made += 1
    await s.flush()
    return made


async def _children_map(s: AsyncSession) -> dict[str | None, list[HierarchyNode]]:
    out: dict[str | None, list[HierarchyNode]] = {}
    for n in (await s.scalars(select(HierarchyNode).order_by(HierarchyNode.name))).all():
        out.setdefault(n.parent_id, []).append(n)
    return out


def _brief(n: HierarchyNode) -> dict:
    return {"id": n.id, "type": n.node_type, "name": n.name, "status": n.status, "company_id": n.company_id}


async def tree(s: AsyncSession, root: str | None = None) -> list[dict]:
    kids = await _children_map(s)

    def build(n: HierarchyNode, depth: int = 0) -> dict:
        return {**_brief(n), "children": [build(c, depth + 1) for c in kids.get(n.id, [])] if depth < 50 else []}

    if root:
        r = await s.get(HierarchyNode, root)
        if not r:
            raise AppError("NOT_FOUND", "Node not found.")
        return [build(r)]
    return [build(n) for n in kids.get(None, [])]


async def ancestors(s: AsyncSession, node_id: str) -> list[HierarchyNode]:
    """Nearest first, ending at the root. A loop in the data stops the walk instead of hanging."""
    out, seen, cur = [], set(), await s.get(HierarchyNode, node_id)
    while cur and cur.id not in seen:
        out.append(cur)
        seen.add(cur.id)
        cur = await s.get(HierarchyNode, cur.parent_id) if cur.parent_id else None
    return out


async def descendants(s: AsyncSession, node_id: str) -> list[HierarchyNode]:
    kids = await _children_map(s)
    out, stack, seen = [], [node_id], {node_id}
    while stack:
        for c in kids.get(stack.pop(), []):
            if c.id not in seen:
                seen.add(c.id)
                out.append(c)
                stack.append(c.id)
    return out


async def create_node(s: AsyncSession, ctx, name: str, node_type: str, parent_id: str | None, company_id: str | None = None) -> HierarchyNode:  # noqa: ANN001
    if node_type not in NODE_TYPES:
        raise AppError("VALIDATION_ERROR", "A node is a parent, a subsidiary or a location.")
    if not (name or "").strip():
        raise AppError("VALIDATION_ERROR", "Give the node a name.")
    parent = await s.get(HierarchyNode, parent_id) if parent_id else None
    if parent_id and not parent:
        raise AppError("NOT_FOUND", "The parent node was not found.")
    if node_type == "location" and (not parent or parent.node_type == "parent"):
        raise AppError("VALIDATION_ERROR", "A location belongs under a subsidiary.")
    n = HierarchyNode(id=uuid7(), node_type=node_type, name=name.strip(), parent_id=parent_id, company_id=company_id)
    s.add(n)
    await s.flush()
    await audit(s, ctx, "hierarchy.node_created", "hierarchy_node", n.id, after={"name": n.name, "type": node_type, "parent": parent_id}, company_id=company_id)
    return n


# ---- inheritance (SAM-177, 178) -----------------------------------------------------------------------------------------------------------
def _stricter(a: float, b: float, direction: str) -> bool:
    """Is a at least as strict as b?"""
    return a <= b if direction == "lower" else a >= b


def check_override(inherited: dict | None, value: float) -> str | None:
    """Plain reason an override is not allowed, or None when it is. `inherited` is the nearest ancestor setting (value, mode, bound, stricter)."""
    if not inherited:
        return None
    iv, mode, bound, d = float(inherited["value"]), inherited["mode"], inherited.get("bound"), inherited["stricter"]
    if mode == "locked":
        return f"This value is locked by {inherited['source_name']}. Ask them to change it."
    if mode == "tighten" and not _stricter(value, iv, d):
        return f"{inherited['source_name']} only lets you tighten this. Use {iv:g} or {'less' if d == 'lower' else 'more'}."
    if mode == "loosen" and not _stricter(value, iv, d) and not (bound is not None and _stricter(value, float(bound), d)):
        return f"{inherited['source_name']} allows this only up to {float(bound):g}." if bound is not None else f"{inherited['source_name']} does not allow this to be loosened."
    return None


async def resolve(s: AsyncSession, node_id: str, key: str) -> dict:
    """The value that applies at a node and where it comes from. An override below an ancestor wins; the ancestor's rules still bound it."""
    chain = await ancestors(s, node_id)
    if not chain:
        raise AppError("NOT_FOUND", "Node not found.")
    rows = {r.node_id: r for r in (await s.scalars(select(HierarchySetting).where(HierarchySetting.key == key, HierarchySetting.node_id.in_([n.id for n in chain])))).all()}
    for n in chain:
        if n.id in rows:
            r = rows[n.id]
            return {"key": key, "value": r.value_json["v"], "source_node": n.id, "source_name": n.name, "own": n.id == node_id, "mode": r.mode, "bound": r.bound, "stricter": r.stricter}
    return {"key": key, "value": None, "source_node": None, "source_name": None, "own": False, "mode": None, "bound": None, "stricter": None}


async def constraints_above(s: AsyncSession, node_id: str, key: str) -> list[dict]:
    """Every ancestor that sets this key, nearest first. An override has to satisfy all of them, not only the nearest, so a rule set at the top still binds a store three levels down."""
    chain = (await ancestors(s, node_id))[1:]
    if not chain:
        return []
    rows = {r.node_id: r for r in (await s.scalars(select(HierarchySetting).where(HierarchySetting.key == key, HierarchySetting.node_id.in_([n.id for n in chain])))).all()}
    return [{"value": rows[n.id].value_json["v"], "mode": rows[n.id].mode, "bound": rows[n.id].bound, "stricter": rows[n.id].stricter, "source_name": n.name, "source_node": n.id} for n in chain if n.id in rows]


async def set_setting(s: AsyncSession, ctx, node_id: str, key: str, value: float, mode: str = "free", bound: float | None = None, stricter: str = "lower", reason: str | None = None) -> dict:  # noqa: ANN001
    if mode not in MODES or stricter not in ("lower", "higher"):
        raise AppError("VALIDATION_ERROR", "Mode must be free, tighten, loosen or locked.")
    if mode == "loosen" and bound is None:
        raise AppError("VALIDATION_ERROR", "Say how far lower nodes may go: give an upper bound.")
    node = await s.get(HierarchyNode, node_id)
    if not node:
        raise AppError("NOT_FOUND", "Node not found.")
    for above in await constraints_above(s, node_id, key):
        why = check_override(above, float(value))
        if why:
            raise AppError("CONFLICT", why)
    # lowering the bar above must not leave a lower node outside the new rule: say which ones
    conflicts = []
    for d in await descendants(s, node_id):
        r = await s.scalar(select(HierarchySetting).where(HierarchySetting.node_id == d.id, HierarchySetting.key == key))
        if r:
            probe = {"value": value, "mode": mode, "bound": bound, "stricter": stricter, "source_name": node.name}
            w = check_override(probe, float(r.value_json["v"]))
            if w:
                conflicts.append({"node": d.name, "value": r.value_json["v"], "why": w})
    if conflicts:
        raise AppError("CONFLICT", f"{len(conflicts)} lower node(s) would be outside this rule, for example {conflicts[0]['node']} at {conflicts[0]['value']}. Change them first.", details={"conflicts": conflicts})
    row = await s.scalar(select(HierarchySetting).where(HierarchySetting.node_id == node_id, HierarchySetting.key == key))
    before = row.value_json["v"] if row else None
    if row:
        row.value_json, row.mode, row.bound, row.stricter = {"v": value}, mode, bound, stricter
    else:
        s.add(HierarchySetting(id=uuid7(), node_id=node_id, key=key, value_json={"v": value}, mode=mode, bound=bound, stricter=stricter))
    await audit(s, ctx, "hierarchy.setting_changed", "hierarchy_node", node_id, before={"v": before}, after={"key": key, "v": value, "mode": mode, "bound": bound}, reason=reason, company_id=node.company_id)
    return await resolve(s, node_id, key)


async def settings_view(s: AsyncSession, node_id: str) -> list[dict]:
    """Every key that applies at the node, each with its source node (SAM-177)."""
    chain = await ancestors(s, node_id)
    keys = sorted({r.key for r in (await s.scalars(select(HierarchySetting).where(HierarchySetting.node_id.in_([n.id for n in chain])))).all()})
    return [await resolve(s, node_id, k) for k in keys]


# ---- change impact and the close-down plan (SAM-183, 184) --------------------------------------------------------------------------------
async def _company_ids(s: AsyncSession, node_id: str) -> list[str]:
    nodes = [await s.get(HierarchyNode, node_id), *await descendants(s, node_id)]
    return [n.company_id for n in nodes if n and n.company_id]


async def impact(s: AsyncSession, node_id: str) -> dict:
    """What closing or divesting this subtree touches, by object type."""
    cids = await _company_ids(s, node_id)
    nodes = 1 + len(await descendants(s, node_id))
    if not cids:
        return {"nodes": nodes, "companies": 0, "counts": {}}
    users = (await s.scalars(select(User.id).where(User.company_id.in_(cids), User.status != "deleted"))).all()

    async def n(model, *where) -> int:  # noqa: ANN001, ANN002
        return await s.scalar(select(func.count()).select_from(model).where(*where)) or 0

    today = utcnow().date().isoformat()
    counts = {
        "users": len(users),
        "sessions": await n(UserSession, UserSession.user_id.in_(users or [""]), UserSession.revoked_at.is_(None)),
        "templates": await n(PaymentTemplate, PaymentTemplate.company_id.in_(cids), PaymentTemplate.status != "suspended"),
        "template_groups": await n(TemplateGroup, TemplateGroup.company_id.in_(cids)),
        "recurring_payments": await n(RecurringSeries, RecurringSeries.company_id.in_(cids), RecurringSeries.status != "ended"),
        "future_payments": await n(Payment, Payment.company_id.in_(cids), Payment.status.in_(OPEN_PAYMENT), Payment.value_date >= today),
        "payees": await n(Payee, Payee.company_id.in_(cids), Payee.status != "deleted"),
        "delegations": await n(Delegation, Delegation.company_id.in_(cids)),
        "api_clients": await n(ApiClient, ApiClient.company_id.in_(cids), ApiClient.status == "active"),
        "webhooks": await n(WebhookSubscription, WebhookSubscription.company_id.in_(cids), WebhookSubscription.active.is_(True)),
    }
    return {"nodes": nodes, "companies": len(cids), "counts": counts}


async def propose(s: AsyncSession, ctx, kind: str, node_id: str, target_parent_id: str | None = None, effective_on: str | None = None, reason: str | None = None) -> HierarchyChange:  # noqa: ANN001
    if kind not in ("move", "acquire", "divest", "close"):
        raise AppError("VALIDATION_ERROR", "Choose move, acquire, divest or close.")
    node = await s.get(HierarchyNode, node_id)
    if not node:
        raise AppError("NOT_FOUND", "Node not found.")
    if kind in ("move", "acquire", "divest") and target_parent_id:
        target = await s.get(HierarchyNode, target_parent_id)
        if not target:
            raise AppError("NOT_FOUND", "The new parent was not found.")
        if target.id == node.id or target.id in {d.id for d in await descendants(s, node_id)}:
            raise AppError("CONFLICT", "A node cannot be moved under itself or one of its own children.")
    if kind == "close" and not (reason or "").strip():
        raise AppError("VALIDATION_ERROR", "Say why this is being closed.")
    plan = {"impact": await impact(s, node_id), "settings_changing": []}
    if kind in ("move", "acquire", "divest") and target_parent_id:
        # rights gained or lost: every setting that applies today versus after the move
        before = {r["key"]: r["value"] for r in await settings_view(s, node_id)}
        chain_after = [n.id for n in await ancestors(s, target_parent_id)]
        rows = (await s.scalars(select(HierarchySetting).where(HierarchySetting.node_id.in_(chain_after)))).all()
        after: dict = {}
        order = {nid: i for i, nid in enumerate(chain_after)}
        for r in sorted(rows, key=lambda r: -order[r.node_id]):
            after[r.key] = r.value_json["v"]
        for k in sorted(set(before) | set(after)):
            if before.get(k) != after.get(k):
                plan["settings_changing"].append({"key": k, "from": before.get(k), "to": after.get(k)})
    ch = HierarchyChange(id=uuid7(), kind=kind, node_id=node_id, target_parent_id=target_parent_id, effective_on=effective_on, plan_json=plan, requested_by=ctx.user_id, reason=reason)
    s.add(ch)
    await audit(s, ctx, "hierarchy.change_proposed", "hierarchy_change", ch.id, after={"kind": kind, "node": node.name, "impact": plan["impact"]["counts"]}, reason=reason, company_id=node.company_id)
    return ch


async def approve(s: AsyncSession, ctx, change_id: str) -> HierarchyChange:  # noqa: ANN001
    ch = await s.get(HierarchyChange, change_id)
    if not ch:
        raise AppError("NOT_FOUND", "Change not found.")
    if ch.status != "preview":
        raise AppError("CONFLICT", "This change is already " + ch.status + ".")
    if ch.requested_by == ctx.user_id:
        raise AppError("FORBIDDEN", "A second person must approve this change. Ask a colleague.", status=403)
    ch.status, ch.approved_by = "approved", ctx.user_id
    await audit(s, ctx, "hierarchy.change_approved", "hierarchy_change", ch.id, after={"kind": ch.kind})
    return ch


async def execute(s: AsyncSession, ctx, change_id: str) -> HierarchyChange:  # noqa: ANN001
    """Run an approved change as one job. Close ends with a certificate listing exactly what was done (SAM-183)."""
    from app.domain.payments import statemachine as sm

    ch = await s.get(HierarchyChange, change_id)
    if not ch or ch.status != "approved":
        raise AppError("CONFLICT", "Only an approved change can run.")
    node = await s.get(HierarchyNode, ch.node_id)
    done: dict[str, int] = {}
    if ch.kind in ("move", "acquire", "divest"):
        node.parent_id = ch.target_parent_id
        done["nodes_moved"] = 1 + len(await descendants(s, node.id))
    else:
        cids = await _company_ids(s, node.id)
        now, today = utcnow(), utcnow().date().isoformat()
        if cids:
            users = (await s.scalars(select(User).where(User.company_id.in_(cids), User.status != "deleted"))).all()
            uids = [u.id for u in users]
            for u in users:
                u.status = "suspended"
            done["users_disabled"] = len(users)
            sess = (await s.scalars(select(UserSession).where(UserSession.user_id.in_(uids or [""]), UserSession.revoked_at.is_(None)))).all()
            for x in sess:
                x.revoked_at = now
            done["sessions_ended"] = len(sess)
            for model, label, upd in ((PaymentTemplate, "templates_deactivated", lambda r: setattr(r, "status", "suspended")), (RecurringSeries, "recurring_cancelled", lambda r: setattr(r, "status", "ended")),
                                      (Payee, "payee_lists_archived", lambda r: setattr(r, "status", "suspended")), (ApiClient, "api_clients_ended", lambda r: setattr(r, "status", "revoked")),
                                      (WebhookSubscription, "webhooks_ended", lambda r: setattr(r, "active", False))):
                rows = (await s.scalars(select(model).where(model.company_id.in_(cids)))).all()
                k = 0
                for r in rows:
                    before = (r.status if hasattr(r, "status") else r.active)
                    if before in ("suspended", "ended", "revoked", "deleted", False):
                        continue
                    upd(r)
                    k += 1
                done[label] = k
            dels = (await s.scalars(select(Delegation).where(Delegation.company_id.in_(cids)))).all()
            for d in dels:
                await s.delete(d)
            done["delegations_removed"] = len(dels)
            pays = (await s.scalars(select(Payment).where(Payment.company_id.in_(cids), Payment.status.in_(OPEN_PAYMENT), Payment.value_date >= today))).all()
            k = 0
            for p in pays:
                if sm.can_transition(p.status, "CANCELLED"):
                    await sm.transition(s, p, "CANCELLED", "system", "Cancelled because the company was closed", ctx=ctx)
                    k += 1
            done["future_payments_cancelled"] = k
            for c in (await s.scalars(select(Company).where(Company.id.in_(cids)))).all():
                c.status, c.status_reason = "closed", "Closed through the hierarchy"
        for n in [node, *await descendants(s, node.id)]:
            n.status, n.status_since = "closed", now
    ch.status = "done"
    body = {"change": ch.id, "kind": ch.kind, "node": node.name, "done": done, "at": utcnow().isoformat(), "by": ctx.user_id, "approved_by": ch.approved_by}
    ch.certificate_json = {**body, "hash": hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()}
    await audit(s, ctx, "hierarchy.change_done", "hierarchy_change", ch.id, after={"kind": ch.kind, "done": done}, company_id=node.company_id)
    return ch


# ---- dormancy (SAM-182) ------------------------------------------------------------------------------------------------------------------
async def mark_dormant(s: AsyncSession, ctx, days: int = 180, now=None) -> list[str]:  # noqa: ANN001
    """BJ-37: a company node with no sign-in and no payment for `days` becomes dormant. Reporting stays; new payments are blocked until it is reactivated."""
    now = now or utcnow()
    cut = now - timedelta(days=days)
    out = []
    for n in (await s.scalars(select(HierarchyNode).where(HierarchyNode.status == "active", HierarchyNode.company_id.is_not(None)))).all():
        login = await s.scalar(select(func.count()).select_from(LoginEvent).where(LoginEvent.company_id == n.company_id, LoginEvent.at >= cut)) or 0
        pay = await s.scalar(select(func.count()).select_from(Payment).where(Payment.company_id == n.company_id, Payment.created_at >= cut)) or 0
        if not login and not pay:
            n.status, n.status_since = "dormant", now
            out.append(n.id)
            await audit(s, ctx, "hierarchy.node_dormant", "hierarchy_node", n.id, after={"days": days}, company_id=n.company_id)
    return out


async def reactivate(s: AsyncSession, ctx, node_id: str, reason: str) -> HierarchyNode:  # noqa: ANN001
    n = await s.get(HierarchyNode, node_id)
    if not n or n.status != "dormant":
        raise AppError("CONFLICT", "Only a dormant node can be reactivated.")
    if len((reason or "").strip()) < 5:
        raise AppError("VALIDATION_ERROR", "Say why it is being reactivated.")
    n.status, n.status_since = "active", utcnow()
    await audit(s, ctx, "hierarchy.node_reactivated", "hierarchy_node", n.id, reason=reason, company_id=n.company_id)
    return n


async def assert_can_pay(s: AsyncSession, company_id: str) -> None:
    """Called when a payment is created: a dormant or closed node cannot start new payments."""
    n = await s.scalar(select(HierarchyNode).where(HierarchyNode.company_id == company_id))
    if n and n.status == "dormant":
        raise AppError("CONFLICT", "This company has been dormant, so new payments are paused. Ask your bank to reactivate it.")
    if n and n.status == "closed":
        raise AppError("CONFLICT", "This company is closed, so it cannot make payments.")


# ---- import (SAM-186) ---------------------------------------------------------------------------------------------------------------------
def parse_csv(text: str) -> tuple[list[dict], list[str]]:
    """Columns: name, type, parent. `parent` names another row in the file (or is empty for a root). Returns rows and plain problems; nothing is written."""
    rows, problems = [], []
    rd = csv.DictReader(io.StringIO(text))
    need = {"name", "type", "parent"}
    if not rd.fieldnames or not need <= {f.strip().lower() for f in rd.fieldnames}:
        return [], ["The file needs the columns: name, type, parent."]
    names: dict[str, int] = {}
    for i, r in enumerate(rd, start=2):
        r = {k.strip().lower(): (v or "").strip() for k, v in r.items() if k}
        if not r["name"]:
            problems.append(f"Row {i}: the name is empty.")
            continue
        if r["type"] not in NODE_TYPES:
            problems.append(f"Row {i}: type must be parent, subsidiary or location.")
        if r["name"] in names:
            problems.append(f"Row {i}: {r['name']} appears twice (first on row {names[r['name']]}).")
        names[r["name"]] = i
        rows.append({**r, "row": i})
    types = {r["name"]: r["type"] for r in rows}
    for r in rows:
        if r["parent"] and r["parent"] not in names:
            problems.append(f"Row {r['row']}: the parent {r['parent']} is not in the file.")
        if r["type"] == "location" and r["parent"] and types.get(r["parent"]) == "parent":
            problems.append(f"Row {r['row']}: a location belongs under a subsidiary.")
    for r in rows:  # loops
        seen, cur = set(), r["name"]
        parents = {x["name"]: x["parent"] for x in rows}
        while cur and cur in parents:
            if cur in seen:
                problems.append(f"Row {r['row']}: {r['name']} is part of a loop.")
                break
            seen.add(cur)
            cur = parents[cur]
    return rows, sorted(set(problems), key=problems.index)


async def import_csv(s: AsyncSession, ctx, text: str, commit: bool) -> dict:  # noqa: ANN001
    rows, problems = parse_csv(text)
    if problems or not commit:
        return {"rows": len(rows), "problems": problems, "created": 0, "preview": [{"name": r["name"], "type": r["type"], "parent": r["parent"] or None} for r in rows[:50]]}
    ids: dict[str, str] = {}
    pending = list(rows)
    guard = 0
    while pending and guard < len(rows) + 2:
        guard += 1
        rest = []
        for r in pending:
            if r["parent"] and r["parent"] not in ids:
                rest.append(r)
                continue
            n = await create_node(s, ctx, r["name"], r["type"], ids.get(r["parent"]) if r["parent"] else None)
            ids[r["name"]] = n.id
        pending = rest
    await audit(s, ctx, "hierarchy.import", "hierarchy_node", None, after={"created": len(ids)}, reason="Hierarchy import")
    return {"rows": len(rows), "problems": [], "created": len(ids), "preview": []}
