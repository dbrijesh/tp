"""System parameters (SAM-103): a registry of global settings with type, range and owner. Values live in the database, are changed through maker-checker and are read from a small in-process cache."""
from __future__ import annotations

from pathlib import Path

import yaml
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError
from app.models.fileops import ConfigChange
from app.models.sam import SystemParam
from app.sam.config import applier

_CATALOGUE: dict[str, dict] | None = None
_VALUES: dict[str, object] = {}


def catalogue() -> dict[str, dict]:
    global _CATALOGUE
    if _CATALOGUE is None:
        rows = yaml.safe_load((Path(__file__).parent / "params.yaml").read_text(encoding="utf-8"))
        keys = [r["key"] for r in rows]
        if len(keys) != len(set(keys)):
            raise RuntimeError("params.yaml has a duplicate key")
        _CATALOGUE = {r["key"]: r for r in rows}
    return _CATALOGUE


def get(key: str):  # noqa: ANN201
    """Current value, or the default when nobody has changed it. Safe to call from anywhere."""
    return _VALUES.get(key, catalogue()[key]["default"])


def validate(key: str, value) -> object:  # noqa: ANN001
    spec = catalogue().get(key)
    if spec is None:
        raise AppError("NOT_FOUND", "That setting does not exist.")
    if spec["type"] == "int":
        try:
            n = int(str(value))
        except ValueError:
            raise AppError("VALIDATION_ERROR", f"{key} must be a whole number.") from None
        if not spec["min"] <= n <= spec["max"]:
            raise AppError("VALIDATION_ERROR", f"{key} must be between {spec['min']} and {spec['max']}.")
        return n
    text = str(value)
    if len(text) > spec.get("max", 500):
        raise AppError("VALIDATION_ERROR", f"{key} can be at most {spec.get('max', 500)} characters.")
    return text


async def load(s: AsyncSession) -> None:
    _VALUES.clear()
    for r in (await s.scalars(select(SystemParam))).all():
        if r.key in catalogue():
            _VALUES[r.key] = r.value_json.get("v")


@applier("system_param")
async def _apply(s: AsyncSession, ch: ConfigChange, back: bool) -> None:
    new = (ch.before_json if back else ch.after_json).get("value")
    row = await s.scalar(select(SystemParam).where(SystemParam.key == ch.object_key))
    if new is None:  # rolling back to "never changed"
        if row is not None:
            await s.delete(row)
        _VALUES.pop(ch.object_key, None)
        return
    if row is None:
        s.add(SystemParam(key=ch.object_key, value_json={"v": new}))
    else:
        row.value_json = {"v": new}
    _VALUES[ch.object_key] = new
