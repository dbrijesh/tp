"""List what OpenRouter offers and check the configured models still exist, support tools and structured output, and what they cost (GW-02, GW-03).
Usage: backend/.venv/Scripts/python scripts/ai_models.py [search words]   (no key needed to list models)"""
from __future__ import annotations

import asyncio
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "backend"))
os.chdir(os.path.join(os.path.dirname(__file__), "..", "backend"))

from app.ai import config  # noqa: E402
from app.ai.gateway.client import OpenRouterClient  # noqa: E402


def per_m(p: str | None) -> str:
    try:
        return f"${float(p) * 1e6:.2f}"
    except (TypeError, ValueError):
        return "?"


async def main() -> None:
    models = {m["id"]: m for m in await OpenRouterClient().list_models()}
    print(f"OpenRouter lists {len(models)} models.\n\nConfigured roles:")
    bad = 0
    for role, r in config.models()["roles"].items():
        for slug in [r["model"], *r.get("fallbacks", [])]:
            m = models.get(slug)
            if not m:
                print(f"  {role:8} {slug:42} NOT FOUND")
                bad += 1
                continue
            sp = set(m.get("supported_parameters") or [])
            print(f"  {role:8} {slug:42} in {per_m(m['pricing'].get('prompt'))} out {per_m(m['pricing'].get('completion'))} /M  ctx {m.get('context_length')}  tools={'tools' in sp} json={'structured_outputs' in sp or 'response_format' in sp}")
    words = [w.lower() for w in sys.argv[1:]]
    if words:
        print("\nMatches:")
        for mid, m in sorted(models.items()):
            if all(w in mid.lower() or w in (m.get("name") or "").lower() for w in words):
                print(f"  {mid:46} in {per_m(m['pricing'].get('prompt'))} out {per_m(m['pricing'].get('completion'))} /M  tools={'tools' in (m.get('supported_parameters') or [])}")
    sys.exit(1 if bad else 0)


asyncio.run(main())
