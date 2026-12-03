"""Idempotency-Key support for POSTs that create money movement (SPEC 9): repeated keys return the original response."""
from __future__ import annotations

import hashlib
import json
from typing import Any

from fastapi import Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError
from app.core.http import conv
from app.models.platform import IdempotencyKey


def _h(payload: Any) -> str:
    return hashlib.sha256(json.dumps(payload, sort_keys=True, default=str).encode()).hexdigest()


async def begin(db: AsyncSession, company_id: str, request: Request, payload: Any) -> tuple[str | None, dict | None]:
    key = request.headers.get("idempotency-key")
    if not key:
        return None, None
    key = f"{request.url.path}:{key}"[:80]
    row = await db.get(IdempotencyKey, (key, company_id))
    if row is None:
        return key, None
    if row.request_hash != _h(payload):
        raise AppError("IDEMPOTENCY_CONFLICT")
    return key, {"replay": True, "status_code": row.status_code, "body": row.response_json}


async def finish(db: AsyncSession, company_id: str, key: str | None, payload: Any, response: dict, status_code: int = 200) -> dict:
    if key:
        db.add(IdempotencyKey(key=key, company_id=company_id, request_hash=_h(payload), response_json=conv(response), status_code=status_code))
    return response
