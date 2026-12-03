"""Prompt files (RT-08): versioned markdown under ai/prompts. A run records each prompt's version and hash so evals can tell which prompt produced which answer."""
from __future__ import annotations

import hashlib
import re
from functools import lru_cache
from pathlib import Path

DIR = Path(__file__).parent / "prompts"


@lru_cache(maxsize=64)
def load(path: str) -> tuple[str, dict]:
    """(body, {version, hash}) for e.g. 'report_analyst/planner'."""
    raw = (DIR / f"{path}.md").read_text(encoding="utf-8")
    m = re.match(r"^---\nversion:\s*(\d+)\n---\n", raw)
    body = raw[m.end():] if m else raw
    return body.strip(), {"version": int(m.group(1)) if m else 0, "hash": hashlib.sha256(raw.encode()).hexdigest()[:10]}


def system_for(agent: str, role: str, catalogue: str, versions: dict | None = None) -> str:
    """Stable part first (shared rules, then the catalogue, then the role prompt) so provider-side prompt caching can work (GW-14)."""
    shared, v0 = load("shared")
    body, v1 = load(f"{agent}/{role}")
    if versions is not None:
        versions[f"{agent}/{role}"] = v1
        versions["shared"] = v0
    return f"{shared}\n\nData models you can query (use describe_model for detail):\n{catalogue}\n\n{body}"
