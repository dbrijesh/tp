"""In-process asyncio event bus + WebSocket fan-out (SPEC 6.7), with a transactional outbox (SPEC 12)."""
from __future__ import annotations

import asyncio
import json
import logging
from collections import defaultdict
from collections.abc import Awaitable, Callable
from typing import Any

from fastapi import WebSocket

log = logging.getLogger("etreasury.events")

Handler = Callable[[str, dict[str, Any]], Awaitable[None]]

EVENT_TYPES = [
    "balance.updated", "transaction.posted", "payment.status_changed", "approval.requested", "alert.created",
    "message.received", "file.processed", "fraud.case_updated", "positive_pay.exception_created", "job.progress",
]


class EventBus:
    def __init__(self) -> None:
        self._handlers: dict[str, list[Handler]] = defaultdict(list)
        self._queue: asyncio.Queue[tuple[str, dict[str, Any]]] | None = None
        self._task: asyncio.Task | None = None
        self._busy = False

    def subscribe(self, event_type: str, handler: Handler) -> None:
        self._handlers[event_type].append(handler)

    def start(self) -> None:
        self._queue = asyncio.Queue()
        self._task = asyncio.create_task(self._run())

    async def stop(self) -> None:
        """Let queued events and the running handler finish, then cancel while idle (cancelling a handler in the middle of a
        database call can leave the loop waiting forever on shutdown)."""
        if not self._task:
            return
        for _ in range(200):
            if (self._queue is None or self._queue.empty()) and not self._busy:
                break
            await asyncio.sleep(0.05)
        self._task.cancel()
        try:
            await self._task
        except (asyncio.CancelledError, Exception):  # noqa: BLE001
            pass
        self._task = None

    def publish(self, event_type: str, payload: dict[str, Any]) -> None:
        """Fire and forget. Safe to call from anywhere in the event loop."""
        if self._queue is None:
            return
        self._queue.put_nowait((event_type, payload))

    async def _run(self) -> None:
        assert self._queue is not None
        while True:
            event_type, payload = await self._queue.get()
            self._busy = True
            try:
                for h in list(self._handlers.get(event_type, [])) + list(self._handlers.get("*", [])):
                    try:
                        await h(event_type, payload)
                    except Exception:  # noqa: BLE001
                        log.exception("event handler failed for %s", event_type)
            finally:
                self._busy = False


bus = EventBus()


class ConnectionManager:
    """WebSocket sessions keyed by company; filtered by company_id on each event."""

    def __init__(self) -> None:
        self.connections: list[tuple[WebSocket, str | None, str | None]] = []  # ws, company_id, user_id

    async def connect(self, ws: WebSocket, company_id: str | None, user_id: str | None) -> None:
        await ws.accept()
        self.connections.append((ws, company_id, user_id))

    def disconnect(self, ws: WebSocket) -> None:
        self.connections = [c for c in self.connections if c[0] is not ws]

    async def broadcast(self, event_type: str, payload: dict[str, Any]) -> None:
        company = payload.get("company_id")
        user = payload.get("user_id")
        msg = json.dumps({"type": event_type, "data": payload}, default=str)
        dead = []
        for ws, cid, uid in self.connections:
            if company and cid and company != cid and cid != "*":
                continue
            if user and uid and user != uid and event_type in ("alert.created", "approval.requested", "message.received"):
                continue
            try:
                await ws.send_text(msg)
            except Exception:  # noqa: BLE001
                dead.append(ws)
        for ws in dead:
            self.disconnect(ws)

    @property
    def count(self) -> int:
        return len(self.connections)


manager = ConnectionManager()


async def _fan_out(event_type: str, payload: dict[str, Any]) -> None:
    await manager.broadcast(event_type, payload)


bus.subscribe("*", _fan_out)
