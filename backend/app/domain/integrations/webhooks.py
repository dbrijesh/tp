"""Webhooks (INT-03): HMAC-SHA256 signed, retry with exponential backoff, delivery log, test-send."""
from __future__ import annotations

import hashlib
import hmac
import json
import logging
from collections import deque
from datetime import timedelta

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import read_session, write_session
from app.core.events import bus
from app.core.types import utcnow, uuid7
from app.models.platform import WebhookDelivery, WebhookSubscription

log = logging.getLogger("etreasury.webhooks")
MAX_ATTEMPTS = 6
ECHO_LOG: deque = deque(maxlen=50)  # local echo endpoint records what it receives (dev)
LOCAL_BASE = "http://127.0.0.1:8000"


def sign(secret: str, timestamp: str, body: str) -> str:
    return "sha256=" + hmac.new(secret.encode(), f"{timestamp}.{body}".encode(), hashlib.sha256).hexdigest()


async def enqueue(s: AsyncSession, sub: WebhookSubscription, event_type: str, payload: dict) -> WebhookDelivery:
    d = WebhookDelivery(id=uuid7(), subscription_id=sub.id, company_id=sub.company_id, event_type=event_type, payload_json=payload, status="pending",
                        next_attempt_at=utcnow())
    s.add(d)
    return d


async def publish_event(s: AsyncSession, company_id: str, event_type: str, payload: dict) -> int:
    subs = (await s.scalars(select(WebhookSubscription).where(WebhookSubscription.company_id == company_id, WebhookSubscription.active.is_(True)))).all()
    n = 0
    for sub in subs:
        if event_type in (sub.events_json or []):
            await enqueue(s, sub, event_type, payload)
            n += 1
    return n


async def _post(url: str, secret: str, event_type: str, delivery_id: str, payload: dict) -> tuple[int | None, str | None, str]:
    body = json.dumps({"id": delivery_id, "type": event_type, "created": utcnow().isoformat(), "data": payload}, default=str)
    ts = str(int(utcnow().timestamp()))
    sig = sign(secret, ts, body)
    try:
        async with httpx.AsyncClient(timeout=5) as c:
            r = await c.post(url, content=body, headers={"Content-Type": "application/json", "X-Signature": sig, "X-Timestamp": ts, "X-Event-Type": event_type})
        return r.status_code, None if r.status_code < 300 else f"HTTP {r.status_code}", sig
    except Exception as e:  # noqa: BLE001
        return None, str(e)[:250], sig


async def attempt_delivery(s: AsyncSession, delivery_id: str) -> None:
    d = await s.get(WebhookDelivery, delivery_id)
    sub = await s.get(WebhookSubscription, d.subscription_id)
    url = sub.url.replace("{local}", LOCAL_BASE)
    code, err, sig = await _post(url, sub.secret, d.event_type, d.id, d.payload_json)
    _apply(d, code, err, sig)


def _apply(d: WebhookDelivery, code: int | None, err: str | None, sig: str) -> None:
    d.attempts += 1
    d.response_code, d.signature = code, sig
    if code and code < 300:
        d.status, d.error, d.next_attempt_at = "delivered", None, None
    elif d.attempts >= MAX_ATTEMPTS:
        d.status, d.error, d.next_attempt_at = "failed", err, None
    else:
        d.status, d.error = "retrying", err
        d.next_attempt_at = utcnow() + timedelta(seconds=min(2 ** d.attempts * 5, 3600))  # exponential backoff


async def process_due() -> int:
    async with read_session() as s:
        due = (await s.scalars(select(WebhookDelivery).where(WebhookDelivery.status.in_(("pending", "retrying")), WebhookDelivery.next_attempt_at <= utcnow())
                               .limit(50))).all()
        jobs = []
        for d in due:
            sub = await s.get(WebhookSubscription, d.subscription_id)
            if sub:
                jobs.append((d.id, sub.url.replace("{local}", LOCAL_BASE), sub.secret, d.event_type, d.payload_json))
    for did, url, secret, et, payload in jobs:
        code, err, sig = await _post(url, secret, et, did, payload)  # network I/O outside the write lock
        async with write_session() as s:
            d = await s.get(WebhookDelivery, did)
            _apply(d, code, err, sig)
    return len(jobs)


# domain events -> webhooks
async def _on_payment_event(event_type: str, payload: dict) -> None:
    if event_type not in ("payment.status_changed", "transaction.posted", "positive_pay.exception_created") or not payload.get("company_id"):
        return
    async with write_session() as s:
        await publish_event(s, payload["company_id"], event_type, payload)


bus.subscribe("*", _on_payment_event)
