"""MFA_REQUIRED=false: user ID and password open the session; the token viewer is off."""
from __future__ import annotations

import pytest

from app.core.config import settings

pytestmark = pytest.mark.asyncio


async def test_password_alone_signs_in_when_mfa_is_off(app_client, monkeypatch):
    monkeypatch.setattr(settings, "mfa_required", False)
    r = await app_client.post("/auth/login", json={"company_id": "northwind", "login_id": "treasurer1", "password": "Demo!2026pass", "fp": "fp-nomfa"})
    assert r.status_code == 200 and r.json().get("access_token") and not r.json().get("mfa_required"), r.text
    me = await app_client.get("/auth/login-page")
    assert me.json()["mfa_required"] is False
    assert (await app_client.get("/dev/token-viewer")).status_code == 404
    bad = await app_client.post("/auth/login", json={"company_id": "northwind", "login_id": "treasurer1", "password": "wrong", "fp": "fp-nomfa"})
    assert bad.status_code == 401


async def test_code_still_asked_by_default(app_client):
    r = await app_client.post("/auth/login", json={"company_id": "northwind", "login_id": "treasurer1", "password": "Demo!2026pass", "fp": "fp-mfa"})
    assert r.json().get("mfa_required") is True
