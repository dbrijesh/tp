"""LLM provider interface (AI-05). The default RuleProvider is a deterministic intent matcher so the prototype works offline;
AnthropicProvider is used when ANTHROPIC_API_KEY is set (it calls the Messages API over httpx with the same tools)."""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Protocol

import httpx

from app.core.config import settings
from app.domain.assistant import tools as T


@dataclass
class Plan:
    calls: list[tuple[str, dict]]
    answer: str | None = None  # used when no tool is needed


class LLMProvider(Protocol):
    name: str

    async def plan(self, message: str, history: list[dict]) -> Plan: ...
    async def compose(self, message: str, results: list[tuple[str, dict, T.ToolResult]], history: list[dict]) -> str: ...


CURRENCIES = r"(usd|eur|gbp|cad|inr|jpy|aud|chf|sgd|cny|mxn)"
REF = r"(pay-\d{4}-\d{4,8})"


class RuleProvider:
    """Regex and keyword intents mapped to tools. Order matters: the most specific patterns come first."""
    name = "rules"

    async def plan(self, message: str, history: list[dict]) -> Plan:  # noqa: C901
        m = message.strip()
        low = m.lower()
        ref = re.search(REF, low)
        # AI-03: draft a transfer
        t = re.search(r"(?:create|make|draft|prepare|set up|new)\s+(?:a\s+)?(?:book\s+|internal\s+)?transfer\s+of\s+(.+?)\s+from\s+(.+?)\s+to\s+(.+?)(?:\s+(?:on|for|by)\s+(.+))?$", low)
        if t:
            amt = T.parse_amount(t.group(1))
            when = T.parse_date(t.group(4) or t.group(3)) if (t.group(4) or re.search(r"tomorrow|today", t.group(3))) else None
            to_text = re.sub(r"\s+(tomorrow|today|on .*|for .*)$", "", t.group(3)).strip()
            if amt:
                return Plan([("draft_transfer", {"amount": float(amt), "from_account": t.group(2).strip(), "to_account": to_text, "date": when.isoformat() if when else None})])
        # requests to act: the assistant only looks things up and prepares drafts, so say so and point to where the person can do it themselves
        if re.match(r"^(?:please\s+|can you\s+|could you\s+|would you\s+)?(?:approve|release|submit|send|pay|cancel|delete|reject|authori[sz]e|execute|process|wire|confirm)\b", low):
            return Plan([("decline_request", {"verb": re.match(r"^(?:please\s+|can you\s+|could you\s+|would you\s+)?(\w+)", low).group(1), "reference": ref.group(1).upper() if ref else None})])
        if ref and re.search(r"\b(held|hold|flag|why .*hold|fraud|review|blocked)\b", low):
            return Plan([("explain_hold", {"reference": ref.group(1)})])
        if ref and re.search(r"\b(why|status|what happened|reject|return|fail|where|rejected|returned|failed)\b", low):
            return Plan([("payment_status", {"reference": ref.group(1)})])
        if ref:
            return Plan([("payment_status", {"reference": ref.group(1)})])
        if re.search(r"(total|combined|overall|sum).*(available|balance)|available balance|how much cash|balance.*(across|in|all)", low) and re.search(CURRENCIES, low) or re.search(r"(total|combined).*balance", low):
            c = re.search(CURRENCIES, low)
            return Plan([("total_balance", {"currency": (c.group(1) if c else "usd").upper()})])
        if re.search(r"\bwires?\b.*(pending|waiting|awaiting).*(approval|approve)|pending approval|waiting for approval|awaiting approval", low):
            over = re.search(r"(?:over|above|greater than|more than|>)\s*(\$?\s*[0-9][0-9,\.]*\s*(?:k|m|mm|million|thousand)?)", low)
            args: dict = {}
            if over:
                a = T.parse_amount(over.group(1))
                if a:
                    args["min_amount"] = float(a)
            if re.search(r"\bwires?\b", low):
                args["rails"] = ["wire_domestic", "wire_intl"]
            return Plan([("pending_approvals", args)])
        if re.search(r"positive pay|check.*(decision|waiting|exception)|exceptions? (today|waiting)|checks? (waiting|need)", low):
            return Plan([("positive_pay_waiting", {})])
        if re.search(r"unread alerts?|new alerts?|my alerts", low):
            return Plan([("unread_alerts", {})])
        e = re.search(r"(?:what (?:does|is|are)|explain|define|meaning of|what's|whats)\s+(?:the\s+|a\s+|an\s+)?(.+?)(?:\s+mean)?\??$", low)
        if e:
            return Plan([("explain_term", {"term": re.sub(r"[?.!]+$", "", e.group(1)).strip()})])
        return Plan([("explain_term", {"term": re.sub(r"[?.!]+$", "", low)[:60]})])

    async def compose(self, message: str, results: list[tuple[str, dict, T.ToolResult]], history: list[dict]) -> str:
        return "\n\n".join(r.summary for _n, _a, r in results)


class AnthropicProvider:
    """Uses the Messages API with tool use. Only enabled when ANTHROPIC_API_KEY is set. Tool execution stays in AssistantService."""
    name = "anthropic"
    system = ("You are the eTreasury assistant for a corporate banking portal. Answer only from tool results. Never claim to have submitted, approved or released a payment: "
              "you can only prepare drafts. If a tool says access is denied, say so plainly. Be brief and cite what you used.")

    async def _call(self, messages: list[dict]) -> dict:
        async with httpx.AsyncClient(timeout=40) as c:
            r = await c.post("https://api.anthropic.com/v1/messages", headers={"x-api-key": settings.anthropic_api_key, "anthropic-version": "2023-06-01", "content-type": "application/json"},
                             json={"model": settings.assistant_model, "max_tokens": 700, "system": self.system, "tools": T.tool_specs(), "messages": messages})
            r.raise_for_status()
            return r.json()

    async def plan(self, message: str, history: list[dict]) -> Plan:
        msgs = [*[{"role": h["role"], "content": h["content"]} for h in history[-6:] if h["role"] in ("user", "assistant")], {"role": "user", "content": message}]
        out = await self._call(msgs)
        calls = [(b["name"], b["input"]) for b in out.get("content", []) if b.get("type") == "tool_use"]
        text = " ".join(b["text"] for b in out.get("content", []) if b.get("type") == "text")
        return Plan(calls, text or None) if calls else Plan([], text or "I could not work out what to look up.")

    async def compose(self, message: str, results: list[tuple[str, dict, T.ToolResult]], history: list[dict]) -> str:
        facts = "\n".join(f"- {n}: {r.summary}" for n, _a, r in results)
        out = await self._call([{"role": "user", "content": f"Question: {message}\n\nTool results:\n{facts}\n\nAnswer the question using only these results."}])
        return " ".join(b["text"] for b in out.get("content", []) if b.get("type") == "text") or facts


def get_provider() -> LLMProvider:
    return AnthropicProvider() if settings.anthropic_api_key else RuleProvider()
