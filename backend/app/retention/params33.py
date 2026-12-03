"""Business and login-policy parameters on the config core (SAM-295, 296, 305): typed, owned, range-checked, effective-dated, readable as of any date."""
from __future__ import annotations

from decimal import Decimal, InvalidOperation
from functools import lru_cache
from pathlib import Path

import yaml
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError
from app.policy import configcore

KIND = "param"
configcore.register_schema(KIND, {"value": object})


@lru_cache(maxsize=1)
def registry() -> dict[str, dict]:
    rows = yaml.safe_load((Path(__file__).resolve().parent / "params.yaml").read_text(encoding="utf-8"))
    keys = [r["key"] for r in rows]
    if len(keys) != len(set(keys)):
        raise RuntimeError("params.yaml has a duplicate key")
    return {r["key"]: r for r in rows}


def check(key: str, value):  # noqa: ANN001, ANN201
    spec = registry().get(key)
    if spec is None:
        raise AppError("NOT_FOUND", "That parameter does not exist.")
    t = spec["type"]
    if t == "int":
        if isinstance(value, bool) or not isinstance(value, int):
            raise AppError("VALIDATION_ERROR", f"{spec['label']} must be a whole number.")
        if not spec["min"] <= value <= spec["max"]:
            raise AppError("VALIDATION_ERROR", f"{spec['label']} must be between {spec['min']} and {spec['max']}.")
    elif t == "bool":
        if not isinstance(value, bool):
            raise AppError("VALIDATION_ERROR", f"{spec['label']} must be yes or no.")
    elif t == "money":
        try:
            v = Decimal(str(value))
        except InvalidOperation:
            raise AppError("VALIDATION_ERROR", f"{spec['label']} must be an amount like 25.00.") from None
        if v != v.quantize(Decimal("0.01")) or not Decimal(spec["min"]) <= v <= Decimal(spec["max"]):
            raise AppError("VALIDATION_ERROR", f"{spec['label']} must be an amount with cents between {spec['min']} and {spec['max']}.")
        value = format(v, "f")
    elif t == "enum":
        if value not in spec["options"]:
            raise AppError("VALIDATION_ERROR", f"{spec['label']} must be one of: {', '.join(spec['options'])}.")
    elif t == "list":
        if not isinstance(value, list) or any(not isinstance(x, str) for x in value):
            raise AppError("VALIDATION_ERROR", f"{spec['label']} must be a list of codes, such as [\"KP\"].")
    else:
        if not isinstance(value, str) or not value.strip() or len(value) > spec.get("max", 200):
            raise AppError("VALIDATION_ERROR", f"{spec['label']} must be text of at most {spec.get('max', 200)} characters.")
    return value


async def value(s: AsyncSession, key: str, as_of=None):  # noqa: ANN001, ANN201
    """The active value, or the default when nobody has changed it. `as_of` replays any past date."""
    spec = registry().get(key)
    if spec is None:
        raise AppError("NOT_FOUND", "That parameter does not exist.")
    b = await configcore.get(s, KIND, key, as_of)
    return b["value"] if b else spec["default"]
