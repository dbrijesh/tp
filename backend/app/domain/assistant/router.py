"""Assistant chat API (AI-01..06). POST /assistant/messages streams server-sent events; ?stream=false returns JSON."""
from __future__ import annotations

import json
import logging

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import audit
from app.core.db import get_db, read_session, write_session
from app.core.deps import Ctx, build_ctx, require
from app.core.errors import AppError
from app.core.http import to_dict
from app.core.types import uuid7
from app.domain.assistant import tools as T
from app.domain.assistant.providers import get_provider
from app.models.platform import AssistantConversation, AssistantMessage, AssistantToolCall

router = APIRouter(tags=["assistant"])
log = logging.getLogger("etreasury.assistant")


class MessageIn(BaseModel):
    text: str = Field(min_length=1, max_length=1000)
    conversation_id: str | None = None


async def converse(s: AsyncSession, ctx: Ctx, body: MessageIn) -> dict:
    """One turn: plan -> run tools (audited) -> compose. Returns the stored assistant message with citations and any draft."""
    conv = await s.get(AssistantConversation, body.conversation_id) if body.conversation_id else None
    if conv is not None and (conv.user_id != ctx.user_id or conv.company_id != ctx.company_id):
        raise AppError("NOT_FOUND", "Conversation not found.")
    if conv is None:
        conv = AssistantConversation(id=uuid7(), company_id=ctx.company_id, user_id=ctx.user_id, title=body.text[:80], created_by=ctx.user_id)
        s.add(conv)
        await s.flush()
    history = [{"role": m.role, "content": m.content} for m in (await s.scalars(select(AssistantMessage).where(AssistantMessage.conversation_id == conv.id).order_by(AssistantMessage.created_at))).all()]
    s.add(AssistantMessage(id=uuid7(), conversation_id=conv.id, role="user", content=body.text, citations_json=[], created_by=ctx.user_id))
    provider = get_provider()
    try:
        plan = await provider.plan(body.text, history)
    except Exception:  # noqa: BLE001  (provider down: fall back to the offline matcher)
        log.exception("assistant provider failed; using rules")
        from app.domain.assistant.providers import RuleProvider

        provider = RuleProvider()
        plan = await provider.plan(body.text, history)
    results = []
    steps = []
    for name, args in plan.calls[:4]:
        try:
            async with s.begin_nested():
                res = await T.run_tool(s, ctx, name, args)
        except AppError as e:
            res = T.ToolResult(e.message, {"error": e.code})
        results.append((name, args, res))
        s.add(AssistantToolCall(id=uuid7(), conversation_id=conv.id, tool=name, args_json=args, result_summary=res.summary[:390], created_by=ctx.user_id))
        await audit(s, ctx, "assistant.tool_call", "assistant_tool", name, after={"args": args, "summary": res.summary[:200], "denied": bool(res.data.get("denied"))})
        steps.append({"tool": name, "args": args, "summary": res.summary, "denied": bool(res.data.get("denied"))})
    answer = plan.answer if not results and plan.answer else await provider.compose(body.text, results, history)
    cites = [c for _n, _a, r in results for c in r.citations]
    draft = next((r.draft for _n, _a, r in results if r.draft), None)
    msg = AssistantMessage(id=uuid7(), conversation_id=conv.id, role="assistant", content=answer, citations_json=cites[:8], draft_json=draft, created_by=ctx.user_id)
    s.add(msg)
    return {"conversation_id": conv.id, "message_id": msg.id, "answer": answer, "citations": cites[:8], "draft": draft, "steps": steps, "provider": provider.name}


@router.post("/assistant/messages")
async def post_message(body: MessageIn, request: Request, stream: bool = Query(True), ctx: Ctx = Depends(require("assistant.use")), db: AsyncSession = Depends(get_db, scope="function")):
    if not stream:
        return await converse(db, ctx, body)
    uid, cid, conv_id = ctx.user_id, ctx.company_id, body.conversation_id

    async def events():  # noqa: ANN202
        def sse(ev: str, data: dict) -> str:
            return f"event: {ev}\ndata: {json.dumps(data, default=str)}\n\n"

        try:
            async with write_session() as s:
                c = await build_ctx(s, uid, cid)
                res = await converse(s, c, MessageIn(text=body.text, conversation_id=conv_id))
            for st in res["steps"]:
                yield sse("tool", st)
            words = res["answer"].split(" ")
            for i in range(0, len(words), 4):
                yield sse("token", {"text": " ".join(words[i:i + 4]) + " "})
            yield sse("done", {k: res[k] for k in ("conversation_id", "message_id", "citations", "draft", "provider")})
        except AppError as e:
            yield sse("error", {"code": e.code, "message": e.message})
        except Exception:  # noqa: BLE001
            log.exception("assistant stream failed")
            yield sse("error", {"code": "INTERNAL", "message": "The assistant hit a problem. Try again."})

    return StreamingResponse(events(), media_type="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@router.get("/assistant/conversations")
async def conversations(ctx: Ctx = Depends(require("assistant.use")), db: AsyncSession = Depends(get_db, scope="function")):
    rows = (await db.scalars(select(AssistantConversation).where(AssistantConversation.user_id == ctx.user_id, AssistantConversation.company_id == ctx.company_id).order_by(AssistantConversation.created_at.desc()).limit(50))).all()
    return {"items": [{"id": c.id, "title": c.title, "created_at": c.created_at.isoformat(timespec="seconds")} for c in rows]}


@router.get("/assistant/conversations/{cid}")
async def conversation(cid: str, ctx: Ctx = Depends(require("assistant.use")), db: AsyncSession = Depends(get_db, scope="function")):
    c = await db.get(AssistantConversation, cid)
    if c is None or c.user_id != ctx.user_id:
        raise AppError("NOT_FOUND", "Conversation not found.")
    msgs = (await db.scalars(select(AssistantMessage).where(AssistantMessage.conversation_id == cid).order_by(AssistantMessage.created_at))).all()
    return {"id": c.id, "title": c.title, "messages": [{"id": m.id, "role": m.role, "content": m.content, "citations": m.citations_json, "draft": m.draft_json, "at": m.created_at.isoformat(timespec="seconds")} for m in msgs]}


@router.delete("/assistant/conversations/{cid}")
async def delete_conversation(cid: str, ctx: Ctx = Depends(require("assistant.use")), db: AsyncSession = Depends(get_db, scope="function")):
    c = await db.get(AssistantConversation, cid)
    if c is None or c.user_id != ctx.user_id:
        raise AppError("NOT_FOUND", "Conversation not found.")
    for m in (await db.scalars(select(AssistantMessage).where(AssistantMessage.conversation_id == cid))).all():
        await db.delete(m)
    await db.flush()
    await db.delete(c)
    return {"ok": True}


@router.get("/assistant/tools")
async def list_tools(ctx: Ctx = Depends(require("assistant.use"))):
    """What the assistant can do for this user (and what it can never do)."""
    return {"tools": [{"name": t.name, "description": t.description, "available": t.perm is None or ctx.has(t.perm)} for t in T.TOOLS.values()],
            "never": ["submit payments", "approve payments or requests", "release payments", "change entitlements or settings"], "provider": get_provider().name}


_ = (read_session, to_dict)
