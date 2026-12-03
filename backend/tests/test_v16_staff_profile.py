"""Bank staff can read their own profile and shared catalogues, but still cannot reach client data."""
from __future__ import annotations

import pytest

from tests.conftest import login

pytestmark = pytest.mark.asyncio


async def test_staff_can_use_me_and_help_but_not_client_endpoints(app_client):
    staff = await login(app_client, None, "platform1", staff=True)
    me = await app_client.get("/me", headers=staff)
    assert me.status_code == 200, me.text
    assert me.json()["user"]["user_type"] == "bank"
    assert (await app_client.get("/me/entitlements", headers=staff)).json()["is_bank"] is True
    assert (await app_client.get("/meta/catalogues", headers=staff)).status_code == 200
    assert (await app_client.get("/help/context", params={"screen_id": "bo-home"}, headers=staff)).status_code == 200
    # business data stays closed to staff on the client side
    for path in ("/accounts/search", "/payments/tab-counts", "/alerts/unread-count", "/payees"):
        r = await (app_client.post(path, headers=staff, json={}) if path.endswith("search") else app_client.get(path, headers=staff))
        assert r.status_code == 403, f"{path} should stay client-only, got {r.status_code}"
