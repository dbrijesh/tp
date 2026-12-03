"""GET requests run in a read-only session that never commits. An endpoint that records something on a GET (mark as read,
first-use defaults, expiry) must say so by using get_db_write, otherwise the change is silently lost."""
from __future__ import annotations

import ast
import pathlib

import pytest

from tests.conftest import login

pytestmark = pytest.mark.asyncio

APP = pathlib.Path(__file__).resolve().parents[1] / "app"


def test_get_endpoints_that_change_data_use_a_committing_session():
    offenders = []
    for p in APP.rglob("*.py"):
        tree = ast.parse(p.read_text(encoding="utf-8"))
        for fn in ast.walk(tree):
            if not isinstance(fn, (ast.AsyncFunctionDef, ast.FunctionDef)):
                continue
            is_get = any(isinstance(d, ast.Call) and isinstance(d.func, ast.Attribute) and d.func.attr == "get" and isinstance(d.func.value, ast.Name) and "router" in d.func.value.id for d in fn.decorator_list)
            if not is_get:
                continue
            writes = any(
                (isinstance(n, ast.Assign) and any(isinstance(t, ast.Attribute) and isinstance(t.value, ast.Name) and t.value.id not in ("self", "request", "ctx", "response") for t in n.targets))
                or (isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr in ("add", "delete") and isinstance(n.func.value, ast.Name) and n.func.value.id in ("db", "s", "session"))
                for n in ast.walk(fn))
            src = ast.get_source_segment(p.read_text(encoding="utf-8"), fn) or ""
            if writes and "get_db_write" not in src.split(":\n", 1)[0] + src[:600]:
                offenders.append(f"{p.relative_to(APP)}:{fn.lineno} {fn.name}")
    assert offenders == [], f"GET handlers that write must depend on get_db_write: {offenders}"


async def test_first_dashboard_is_persisted_and_editable(app_client):
    h = await login(app_client, "northwind", "viewer2")  # a user nobody has opened a dashboard for yet
    first = (await app_client.get("/dashboards", headers=h)).json()["items"]
    again = (await app_client.get("/dashboards", headers=h)).json()["items"]
    assert len(first) == 1 and [d["id"] for d in again] == [first[0]["id"]], "the default dashboard must keep the same id between requests"


async def test_opening_an_alert_and_a_document_marks_them_read(app_client):
    h = await login(app_client, "northwind", "treasurer1")
    unread = (await app_client.post("/alerts/search", headers=h, json={"state": "unread", "limit": 5})).json()["items"]
    if unread:
        aid = unread[0]["id"]
        assert (await app_client.get(f"/alerts/{aid}", headers=h)).status_code == 200
        after = (await app_client.post("/alerts/search", headers=h, json={"state": "unread", "limit": 200})).json()["items"]
        assert aid not in [a["id"] for a in after]
    docs = (await app_client.get("/documents", params={"unread": True, "limit": 5}, headers=h)).json()["items"]
    if docs:
        did = docs[0]["id"]
        assert (await app_client.get(f"/documents/{did}", headers=h)).status_code == 200
        again = (await app_client.get("/documents", params={"unread": True, "limit": 200}, headers=h)).json()["items"]
        assert did not in [d["id"] for d in again]
