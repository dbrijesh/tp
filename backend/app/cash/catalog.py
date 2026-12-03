"""Cash catalogues are data (CLAUDE.md): categories, levers, optimiser actions and stress templates live in YAML next to this file and are validated at startup."""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path

import yaml

DIR = Path(__file__).parent


class CatalogueError(ValueError):
    pass


@lru_cache(maxsize=1)
def categories() -> dict:
    d = yaml.safe_load((DIR / "categories.yaml").read_text(encoding="utf-8"))
    cats = {c["code"]: c for c in d["categories"]}
    for c in cats.values():
        if c["direction"] not in ("in", "out") or c["group"] not in d["groups"]:
            raise CatalogueError(f"Category {c['code']} has a bad direction or group.")
    for side, m in d["txn_map"].items():
        for target in m.values():
            if target not in cats:
                raise CatalogueError(f"txn_map {side} points at unknown category {target}.")
    return {"categories": cats, "groups": d["groups"], "txn_map": d["txn_map"]}


def category_names() -> dict[str, str]:
    return {k: v["name"] for k, v in categories()["categories"].items()}


def group_of() -> dict[str, str]:
    return {k: v["group"] for k, v in categories()["categories"].items()}


def never_defer() -> set[str]:
    return {k for k, v in categories()["categories"].items() if v.get("never_defer")} | set(actions().get("never_defer", []))


def txn_category(txn_cat: str | None, dc: str) -> str:
    m = categories()["txn_map"]["C" if dc == "C" else "D"]
    return m.get(txn_cat or "", m["*"])


@lru_cache(maxsize=1)
def levers() -> dict:
    d = yaml.safe_load((DIR / "levers.yaml").read_text(encoding="utf-8"))["levers"]
    for k, v in d.items():
        if "label" not in v or "params" not in v:
            raise CatalogueError(f"Lever {k} needs a label and params.")
    return d


@lru_cache(maxsize=1)
def actions() -> dict:
    d = yaml.safe_load((DIR / "actions.yaml").read_text(encoding="utf-8"))
    return {**d["actions"], "never_defer": d.get("never_defer", [])}


@lru_cache(maxsize=1)
def stress_templates() -> dict[str, dict]:
    out = {}
    known = set(levers())
    for f in sorted((DIR / "stress").glob("*.yaml")):
        t = yaml.safe_load(f.read_text(encoding="utf-8"))
        for lv in t["levers"]:
            if lv["type"] not in known:
                raise CatalogueError(f"Stress template {t['code']} uses unknown lever {lv['type']}.")
        out[t["code"]] = {**t, "published_by": "built-in"}
    return out


def validate() -> dict:
    """Called at startup: load everything once so a bad catalogue stops the app with a clear message."""
    return {"categories": len(categories()["categories"]), "levers": len(levers()), "actions": len(actions()) - 1, "stress": len(stress_templates())}
