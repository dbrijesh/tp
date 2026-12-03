"""AGT-35 Privacy Request Assistant (SPEC_BANK_ADMIN 8, SAM-302). It finds where a person's data is across the data classes, says which classes are on hold or must be kept,
and proposes the inventory. A privacy officer accepts it, and then decides what to delete. It never deletes anything."""
from __future__ import annotations

import re

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.platform import Output, RunContext, handler, kind
from app.agents.tools import ToolResult, agent_tool
from app.core.deps import Ctx
from app.core.errors import AppError
from app.models.gov33 import PrivacyRequest, RetentionHold
from app.retention import privacy as pv
from app.retention import service as rt

UUID = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")


def _c(kind_: str, id_: str, label: str, link: str) -> dict:
    return {"kind": kind_, "id": id_, "label": label, "link": link}


@agent_tool("privacy_inventory", "read", "bo.privacy.view", "Where a person's data is, by data class, with what is on hold and what must be kept.")
async def privacy_inventory(s: AsyncSession, ctx: Ctx, a: dict) -> ToolResult:
    r = await s.get(PrivacyRequest, a.get("request_id") or "")
    if r is None:
        raise AppError("NOT_FOUND", "I could not find that privacy request. Give me its id.")
    if r.status not in ("verified", "discovered"):
        raise AppError("INVALID_STATE", "Confirm who is asking before the data is gathered.")
    inv = await pv.inventory(s, r)
    holds = (await s.scalars(select(RetentionHold).where(RetentionHold.status == "active"))).all()
    held = sorted({h.scope_id for h in holds if h.scope_type == "data_class"})
    rs = rt.effective(await rt.rules(s))
    keep = [{"class": i["class"], "days": rs.get(i["class"], {}).get("days")} for i in inv if i["class"] in pv.KEEP_CLASSES]
    total = sum(i["records"] for i in inv)
    return ToolResult(f"Found {total} records in {len(inv)} data classes.", {"request_id": r.id, "inventory": inv, "records": total, "classes": len(inv), "held_classes": held, "must_keep": keep},
                      [_c("privacy_request", r.id, "Privacy request", "/backoffice/sam/privacy")])


@handler("AGT-35")
async def privacy_assistant(rc: RunContext, text: str, context: dict) -> Output:
    m = UUID.search(text or "") or (UUID.search(str(context.get("request_id") or "")) if context else None)
    if not m:
        return Output("Give me the id of the privacy request and I will find where the data is.", [], {"tools": [], "answered": False}, [])
    try:
        r = await rc.call("privacy_inventory", {"request_id": m.group(0)})
    except AppError as e:
        return Output(e.message, [], {"tools": ["privacy_inventory"], "answered": False}, [])
    d = r.data
    if d.get("error") or d.get("denied"):  # the tool reports its own refusals as a result, not as an exception
        return Output(r.summary, [], {"tools": ["privacy_inventory"], "answered": False}, [])
    lines = [f"{i['class'].replace('_', ' ')}: {i['records']} records" for i in d["inventory"]]
    notes = []
    if d["held_classes"]:
        notes.append(f"On legal hold: {', '.join(d['held_classes'])}.")
    if d["must_keep"]:
        notes.append("Must be kept: " + ", ".join(f"{k['class'].replace('_', ' ')}" for k in d["must_keep"]) + ".")
    await rc.propose("privacy_plan", f"Record the data inventory for request {d['request_id'][:8]}", {"request_id": d["request_id"], "inventory": d["inventory"]}, 80, [], {"records": d["records"]})
    msg = f"{r.summary} " + "; ".join(lines) + ". " + " ".join(notes) + " Nothing is deleted. The privacy officer accepts the inventory, then decides what goes."
    return Output(msg, r.citations, {"tools": ["privacy_inventory"], "answered": True}, ["Check the classes that must be kept before you plan a deletion"])


@kind("privacy_plan", "bo.privacy.act")
async def _accept_plan(s: AsyncSession, ctx: Ctx, p, payload: dict) -> tuple[str, str]:  # noqa: ANN001
    r = await pv.discover(s, ctx, payload["request_id"], payload["inventory"])
    return "privacy_request", r.id
