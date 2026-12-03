"""Test harness: a fresh SQLite file migrated and seeded once per session; the app runs in-process through httpx."""
from __future__ import annotations

import os
import random
from pathlib import Path

TEST_DB = Path(__file__).resolve().parents[1] / "data" / "test.db"
os.environ["DATABASE_URL"] = f"sqlite+aiosqlite:///{TEST_DB.as_posix()}"
os.environ["DISABLE_SCHEDULER"] = "1"
os.environ["SEED_TINY"] = "1"
os.environ["TOTP_REPLAY_PROTECTION"] = "false"
os.environ["LOGIN_IP_LIMIT"] = "100000"
os.environ["FRAUD_VELOCITY_MULTIPLIER"] = "1000"
os.environ["BO_DUAL_CONTROL"] = "0"
os.environ["MFA_REQUIRED"] = "true"   # a demo .env may turn MFA off; the suite signs in with codes (test_mfa_off.py turns it off itself)
os.environ["API_RATE_LIMIT_PER_MIN"] = "1000000"
os.environ["HUB_SPEED"] = "100000"  # payment hub answers (almost) instantly in tests
os.environ["OPENROUTER_API_KEY"] = ""   # tests never call a real model or spend money, whatever .env says; the live path is tested against a fake provider
os.environ["AI_MODE"] = "offline"
os.environ.setdefault("ENV", "dev")

import httpx  # noqa: E402
import pyotp  # noqa: E402
import pytest  # noqa: E402
import pytest_asyncio  # noqa: E402

from app.core import security  # noqa: E402


@pytest.fixture(scope="session", autouse=True)
def _database():
    TEST_DB.parent.mkdir(exist_ok=True)
    for sfx in ("", "-wal", "-shm"):
        Path(str(TEST_DB) + sfx).unlink(missing_ok=True)
    from datetime import UTC, datetime, timedelta

    from app.core.clock import clock
    from app.seed import db as seeddb
    from app.seed import orchestrate
    from app.seed.__main__ import run_migrations

    # Freeze the clock at 10:00 bank time on a business day so cut-off logic is deterministic whatever time the suite runs.
    t = clock.bank_now()
    while t.weekday() >= 5:
        t -= timedelta(days=1)
    clock.freeze(t.replace(hour=10, minute=0, second=0, microsecond=0).astimezone(UTC))
    run_migrations()
    eng = seeddb.make_engine()
    orchestrate.run(eng, random.Random(20261002), 0.1)
    eng.dispose()
    yield


@pytest_asyncio.fixture(scope="session")
async def app_client(_database):
    from app.core.calendars import calendars
    from app.core.db import read_session
    from app.core.events import bus
    from app.main import app

    bus.start()
    async with read_session() as s:
        await calendars.load(s)
    from app.core.bootstrap import bootstrap_enhancements
    await bootstrap_enhancements()
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test/api/v1") as c:
        yield c
    await bus.stop()


async def login(client: httpx.AsyncClient, company: str | None, login_id: str, staff: bool = False, headers: dict | None = None) -> dict:
    """Full login + MFA; returns Authorization headers."""
    url = "/auth/bo/login" if staff else "/auth/login"
    r = await client.post(url, json={"company_id": company, "login_id": login_id, "password": "Demo!2026pass", "fp": f"fp-{company}-{login_id}"}, headers=headers)
    assert r.status_code == 200, r.text
    d = r.json()
    secret = security.deterministic_totp_secret(f"{'bank' if staff else company}:{login_id}")
    code = pyotp.TOTP(secret).now()
    r = await client.post("/auth/mfa/verify", json={"mfa_token": d["mfa_token"], "code": code})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


async def step_up(client: httpx.AsyncClient, headers: dict, company: str, login_id: str, challenge_id: str) -> dict:
    secret = security.deterministic_totp_secret(f"{company}:{login_id}")
    # a TOTP time step can only be used once per factor: step into the next window if needed
    import time

    r = None
    for _ in range(2):
        r = await client.post(f"/auth/step-up/{challenge_id}", json={"code": pyotp.TOTP(secret).now()}, headers=headers)
        if r.status_code == 200:
            break
        time.sleep(30 - int(time.time()) % 30 + 0.5)
    assert r is not None and r.status_code == 200, r.text
    return {**headers, "X-Step-Up-Token": r.json()["step_up_token"]}


async def call_with_step_up(client, method: str, url: str, headers: dict, company: str, login_id: str, **kw):  # noqa: ANN001, ANN201
    """Performs a request; if STEP_UP_REQUIRED, completes the challenge and retries (AUTH-03)."""
    r = await client.request(method, url, headers=headers, **kw)
    if r.status_code == 401 and r.json().get("error", {}).get("code") == "STEP_UP_REQUIRED":
        h2 = await step_up(client, headers, company, login_id, r.json()["error"]["details"]["challenge_id"])
        r = await client.request(method, url, headers=h2, **kw)
    return r


_ = random



@pytest.fixture(autouse=True)
def _no_real_model_calls(monkeypatch):
    """Safety net: a test that reaches OpenRouter without a fake provider fails instead of spending money."""
    import httpx

    from app.ai.gateway.client import OpenRouterClient

    class _Blocked(httpx.AsyncBaseTransport):
        async def handle_async_request(self, request):
            raise AssertionError(f"A test tried to call {request.url.host}. Use the fake provider in tests/ai/test_live_path.py.")
    monkeypatch.setattr(OpenRouterClient, "default_transport", _Blocked())
