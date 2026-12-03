"""Agent LLM providers (SPEC_ENHANCEMENTS AGT-P08). OfflineProvider is deterministic (keyword intents and templates) so every agent works with no key.
AnthropicProvider is used only for wording when ANTHROPIC_API_KEY is set; any failure falls back to the offline provider, and tool choice and numbers never depend on it."""
from __future__ import annotations

import logging
import re
from typing import Protocol

import httpx

from app.agents import safety
from app.core.config import settings

log = logging.getLogger("etreasury.agents")
RATES_MICROS_PER_1K = {"small": (800, 4000), "large": (3000, 15000)}  # input, output; the offline provider is free


class AgentProvider(Protocol):
    name: str

    def classify(self, text: str, intents: dict[str, list[str]]) -> str | None: ...
    async def polish(self, agent_prompt: str, draft: str, tier: str) -> tuple[str, int, int]: ...


class OfflineProvider:
    name = "offline"

    def classify(self, text: str, intents: dict[str, list[str]]) -> str | None:
        """Score each intent by keyword hits; the highest wins, ties go to the first listed."""
        low = (text or "").lower()
        best, score = None, 0
        for name, words in intents.items():
            n = sum(1 for w in words if re.search(w, low))
            if n > score:
                best, score = name, n
        return best

    async def polish(self, agent_prompt: str, draft: str, tier: str) -> tuple[str, int, int]:
        return draft, 0, 0


class AnthropicProvider(OfflineProvider):
    """Rewrites the offline draft in a friendlier voice. Figures are re-checked afterwards; if they changed, the draft is kept."""
    name = "anthropic"

    async def polish(self, agent_prompt: str, draft: str, tier: str) -> tuple[str, int, int]:
        model = "claude-opus-5-5" if tier == "large" else "claude-haiku-5-5"
        masked = safety.mask_text(draft)
        try:
            async with httpx.AsyncClient(timeout=20) as c:
                r = await c.post("https://api.anthropic.com/v1/messages", headers={"x-api-key": settings.anthropic_api_key, "anthropic-version": "2023-06-01"},
                                 json={"model": model, "max_tokens": 600, "system": agent_prompt + " Rewrite the draft in plain, short sentences. Keep every number exactly as written. Add nothing new.",
                                       "messages": [{"role": "user", "content": safety.quote_data("draft", masked)}]})
            r.raise_for_status()
            j = r.json()
            text = "".join(b.get("text", "") for b in j.get("content", []))
            if safety.numbers_in(text) != safety.numbers_in(masked):
                return draft, 0, 0
            u = j.get("usage", {})
            return (text or draft), int(u.get("input_tokens", 0)), int(u.get("output_tokens", 0))
        except Exception:  # noqa: BLE001
            log.warning("agent provider failed; using the offline draft")
            return draft, 0, 0


def get_provider() -> AgentProvider:
    return AnthropicProvider() if getattr(settings, "anthropic_api_key", None) else OfflineProvider()


def cost_micros(tier: str, tin: int, tout: int) -> int:
    ri, ro = RATES_MICROS_PER_1K.get(tier, RATES_MICROS_PER_1K["small"])
    return (tin * ri + tout * ro) // 1000


def estimate_tokens(text: str) -> int:
    return max(1, len(text or "") // 4)
