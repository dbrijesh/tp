"""AI configuration (GW-01): model roles, limits and provider policy come from models.yaml; mode and budgets from settings. Nothing model-specific is in code."""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml

from app.core.config import settings

DIR = Path(__file__).parent
ROLES = ("planner", "writer", "fast", "vision", "critic")


@lru_cache(maxsize=1)
def models() -> dict[str, Any]:
    return yaml.safe_load((DIR / "config" / "models.yaml").read_text(encoding="utf-8"))


def reload() -> None:
    models.cache_clear()


def role(name: str) -> dict[str, Any]:
    r = models()["roles"].get(name)
    if r is None:
        raise KeyError(f"No model role called '{name}'. Roles are: {', '.join(ROLES)}.")
    return r


def limits() -> dict[str, Any]:
    return models().get("limits", {})


def provider_policy() -> dict[str, Any]:
    p = dict(models().get("provider", {}))
    if settings.ai_privacy != "strict":
        p["zdr"] = False
    return p


def has_key() -> bool:
    return bool(settings.openrouter_api_key)


def mode() -> str:
    """live | record | replay | offline. Empty AI_MODE means live when a key is set, otherwise offline."""
    m = (settings.ai_mode or "").strip().lower()
    if m in ("live", "record", "replay", "offline"):
        return m if (m in ("offline", "replay") or has_key()) else "offline"
    return "live" if has_key() else "offline"


def strict() -> bool:
    return settings.ai_privacy == "strict"


def key_hint() -> dict[str, Any]:
    k = settings.openrouter_api_key
    return {"configured": bool(k), "last4": k[-4:] if k else None}  # SEC-01: never more than the last four characters
