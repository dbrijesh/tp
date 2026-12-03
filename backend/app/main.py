"""FastAPI application. One process runs the API, the scheduler and the simulators (SPEC 4.2, 4.3)."""
from __future__ import annotations

import logging
import time
import uuid
from collections import defaultdict, deque
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles

from app.core.config import settings
from app.core import http as _http  # noqa: F401  (patches JSON encoders: Decimal -> string)
from app.core.errors import install_error_handlers
from app.core.events import bus, manager
from app.core.logging import setup_logging

setup_logging()
log = logging.getLogger("etreasury")

METRICS: dict[str, float] = defaultdict(float)
_HITS: dict[str, deque] = defaultdict(deque)
RATE_LIMIT = settings.api_rate_limit_per_min  # requests per minute per client IP (general API protection)


@asynccontextmanager
async def lifespan(app: FastAPI):
    from app.core.calendars import calendars
    from app.core.db import read_session
    from app.workers import scheduler

    bus.start()
    from app.retention import classes as data_classes

    data_classes.check()  # SAM-298: a table or event family without a data class stops the app
    try:
        async with read_session() as s:
            await calendars.load(s)
            from app.domain.backoffice.platform import load_overrides

            await load_overrides(s)
            from app.sam import params as sam_params

            await sam_params.load(s)
    except Exception:  # noqa: BLE001  (fresh DB before migrate/seed)
        log.warning("Calendars not loaded: run scripts/migrate and scripts/seed first.")
    try:
        from app.core.bootstrap import bootstrap_enhancements

        await bootstrap_enhancements()
    except Exception:  # noqa: BLE001
        log.exception("Enhancement catalogues could not be loaded. Run scripts/migrate first, then restart.")
        if settings.env != "dev":
            raise
    try:
        from app.cash import catalog as cash_catalog

        log.info("Cash catalogues loaded: %s", cash_catalog.validate())
    except Exception:  # noqa: BLE001
        log.exception("Cash catalogues are invalid. Fix the YAML under backend/app/cash, then restart.")
        if settings.env != "dev":
            raise
    scheduler.start()
    log.info("eTreasury %s started (env=%s)", settings.release_version, settings.env)
    yield
    scheduler.stop()
    await bus.stop()


app = FastAPI(title="eTreasury Platform API", version=settings.release_version, lifespan=lifespan,
              description="Prototype eTreasury platform for Demo Bank. All external systems are simulated.")
install_error_handlers(app)
app.add_middleware(CORSMiddleware, allow_origins=settings.cors_origins.split(","), allow_credentials=True, allow_methods=["*"],
                   allow_headers=["*"], expose_headers=["X-Trace-Id"])


@app.middleware("http")
async def base_middleware(request: Request, call_next):  # noqa: ANN001
    request.state.trace_id = request.headers.get("x-trace-id") or uuid.uuid4().hex[:16]
    ip = request.headers.get("x-demo-ip") or (request.client.host if request.client else "x")
    now = time.monotonic()
    q = _HITS[ip]
    while q and now - q[0] > 60:
        q.popleft()
    q.append(now)
    if len(q) > RATE_LIMIT and request.url.path.startswith("/api"):
        return JSONResponse({"error": {"code": "RATE_LIMITED", "message": "Too many requests. Wait a moment and try again.", "details": {},
                                       "trace_id": request.state.trace_id}}, status_code=429)
    start = time.perf_counter()
    response = await call_next(request)
    dur = time.perf_counter() - start
    METRICS["http_requests_total"] += 1
    METRICS["http_request_seconds_sum"] += dur
    if response.status_code >= 500:
        METRICS["http_5xx_total"] += 1
    response.headers["X-Trace-Id"] = request.state.trace_id
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
    response.headers["Cache-Control"] = response.headers.get("Cache-Control", "no-store") if request.url.path.startswith("/api") else response.headers.get("Cache-Control", "no-cache")
    if not request.url.path.startswith("/api"):
        response.headers["Content-Security-Policy"] = ("default-src 'self'; img-src 'self' data: blob:; media-src 'self' blob: https:; "
                                                       "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; font-src 'self' https://fonts.gstatic.com; "
                                                       "connect-src 'self' ws: wss:; frame-ancestors 'none'")
    if request.url.path.startswith("/api"):
        log.info("%s %s %s %.0fms trace=%s", request.method, request.url.path, response.status_code, dur * 1000, request.state.trace_id)
    return response


def _include_routers() -> None:
    from app.api import all_routers

    for r in all_routers():
        app.include_router(r, prefix="/api/v1")


_include_routers()


@app.get("/health", include_in_schema=False)
async def health():
    return {"status": "ok", "version": settings.release_version}


@app.get("/ready", include_in_schema=False)
async def ready():
    from sqlalchemy import text

    from app.core.db import read_session

    async with read_session() as s:
        await s.execute(text("select 1"))
    return {"status": "ready"}


@app.get("/metrics", include_in_schema=False)
async def metrics():
    lines = [f"{k} {v}" for k, v in METRICS.items()]
    lines.append(f"ws_connections {manager.count}")
    return PlainTextResponse("\n".join(lines) + "\n")


@app.websocket("/ws")
async def ws_endpoint(ws: WebSocket):
    from app.core.db import read_session
    from app.core.security import decode_jwt
    from app.models.identity import User, UserSession

    token = ws.query_params.get("token", "")
    try:
        claims = decode_jwt(token)
        async with read_session() as s:
            sess = await s.get(UserSession, claims["sid"])
            user = await s.get(User, sess.user_id) if sess and not sess.revoked_at else None
        if user is None:
            raise ValueError("no user")
    except Exception:  # noqa: BLE001
        await ws.close(code=4401)
        return
    cid = sess.active_company_id or user.company_id
    await manager.connect(ws, "*" if user.user_type == "bank" else cid, user.id)
    try:
        await ws.send_text('{"type":"hello","data":{}}')
        while True:
            msg = await ws.receive_text()
            if msg == "ping":
                await ws.send_text('{"type":"pong","data":{}}')
    except WebSocketDisconnect:
        pass
    finally:
        manager.disconnect(ws)


# Serve the built frontend if present (single-process deployment). In dev, Vite serves it and proxies /api and /ws.
_dist = Path(__file__).resolve().parents[2] / "frontend" / "dist"
if _dist.exists():
    app.mount("/assets", StaticFiles(directory=_dist / "assets"), name="assets")

    @app.get("/{full_path:path}", include_in_schema=False)
    async def spa(full_path: str):
        f = _dist / full_path
        return FileResponse(f if f.is_file() else _dist / "index.html")
