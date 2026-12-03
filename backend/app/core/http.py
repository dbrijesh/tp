"""Serialisation + pagination helpers. Money is sent as strings (never float) - SPEC 9 / CLAUDE.md."""
from __future__ import annotations

import base64
import json
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from fastapi.encoders import ENCODERS_BY_TYPE
from sqlalchemy import Select, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.inspection import inspect

ENCODERS_BY_TYPE[Decimal] = lambda d: format(d, "f")  # noqa: E731  (string, not float)
ENCODERS_BY_TYPE[datetime] = lambda d: d.isoformat()  # noqa: E731


def money_str(v: Decimal | None) -> str | None:
    return None if v is None else format(v.quantize(Decimal("0.0001")).normalize() if v == v.to_integral() else v, "f")


def to_dict(obj: Any, include: list[str] | None = None, exclude: set[str] | None = None) -> dict:
    """ORM row -> JSON-safe dict (Decimal as string, datetimes ISO)."""
    mapper = inspect(obj).mapper
    out: dict[str, Any] = {}
    for col in mapper.column_attrs:
        k = col.key
        if include is not None and k not in include:
            continue
        if exclude and k in exclude:
            continue
        out[k] = conv(getattr(obj, k))
    return out


def conv(v: Any) -> Any:
    if isinstance(v, Decimal):
        return format(v, "f")
    if isinstance(v, datetime):
        return v.isoformat()
    if isinstance(v, date):
        return v.isoformat()
    if isinstance(v, dict):
        return {k: conv(x) for k, x in v.items()}
    if isinstance(v, (list, tuple, set)):
        return [conv(x) for x in v]
    return v


def enc_cursor(data: dict) -> str:
    return base64.urlsafe_b64encode(json.dumps(data, default=str).encode()).decode()


def dec_cursor(cur: str | None) -> dict | None:
    if not cur:
        return None
    try:
        return json.loads(base64.urlsafe_b64decode(cur.encode()))
    except Exception:  # noqa: BLE001
        return None


async def paginate_offset(s: AsyncSession, stmt: Select, limit: int = 100, cursor: str | None = None, count: bool = True,
                          mapper=None) -> dict:  # noqa: ANN001
    """Simple offset cursor for small/medium tables. Transactions and payments use keyset pagination instead."""
    cur = dec_cursor(cursor) or {"o": 0}
    off = int(cur.get("o", 0))
    rows = (await s.scalars(stmt.limit(limit + 1).offset(off))).all() if mapper is None else (await s.execute(stmt.limit(limit + 1).offset(off))).all()
    has_more = len(rows) > limit
    rows = rows[:limit]
    total = None
    if count:
        total = (await s.scalar(select(func.count()).select_from(stmt.order_by(None).subquery()))) or 0
    return {"items": rows, "next_cursor": enc_cursor({"o": off + limit}) if has_more else None, "total": total}
