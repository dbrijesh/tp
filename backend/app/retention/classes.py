"""Data classes (SAM-298): which class each table and event family belongs to, and the startup check that fails when one has none."""
from __future__ import annotations

from fnmatch import fnmatchcase
from functools import lru_cache
from pathlib import Path

import yaml


@lru_cache(maxsize=1)
def catalogue() -> dict:
    d = yaml.safe_load((Path(__file__).resolve().parent / "data_classes.yaml").read_text(encoding="utf-8"))
    ids = [c["id"] for c in d["classes"]]
    if len(ids) != len(set(ids)):
        raise RuntimeError("data_classes.yaml has a duplicate class")
    bad = [f"{k}: {v}" for k, v in d["events"].items() if v not in ids]
    if bad:
        raise RuntimeError(f"data_classes.yaml: unknown class for event {bad[0]}")
    return d


def classes() -> dict[str, dict]:
    return {c["id"]: c for c in catalogue()["classes"]}


def classify(table: str) -> str | None:
    """Exact names win over patterns, so a table can be pulled out of a broad pattern."""
    for c in catalogue()["classes"]:
        if table in c["tables"]:
            return c["id"]
    for c in catalogue()["classes"]:
        if any("*" in p and fnmatchcase(table, p) for p in c["tables"]):
            return c["id"]
    return None


def tables_of(class_id: str) -> list[str]:
    from app.models.base import Base

    return sorted(t for t in Base.metadata.tables if classify(t) == class_id)


def unclassified() -> dict[str, list[str]]:
    import app.models  # noqa: F401
    from app.events.port import catalog as _families
    from app.models.base import Base

    ev = catalogue()["events"]
    return {"tables": sorted(t for t in Base.metadata.tables if classify(t) is None), "events": sorted(f for f in _families() if f not in ev)}


def check() -> None:
    """Called at startup. A new table or event family without a data class stops the app."""
    u = unclassified()
    if u["tables"] or u["events"]:
        raise RuntimeError(f"Every table and event family needs a data class in app/retention/data_classes.yaml. Missing: tables {u['tables']}, event families {u['events']}")
