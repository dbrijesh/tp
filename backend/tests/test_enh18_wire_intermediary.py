"""NOTE-20: an intermediary bank can be added to a wire (BIC or ABA, name, account) and reaches the wire message."""
from __future__ import annotations

import pytest

from app.core.db import read_session
from app.domain.payments import messages
from sqlalchemy import select

from app.models.identity import LegalEntity
from app.models.payments import Payment
from tests.conftest import login
from tests.test_phase4_payments import find_account, pick_payee


@pytest.fixture(scope="module")
async def init1(app_client):
    return await login(app_client, "northwind", "init1")


def _body(acct, payee, **extra):
    return {"rail": "wire_intl", "payment_type": "usd_wire", "payment_subtype": "mt103_pacs008", "debit_account_id": acct["id"], "payee_id": payee["id"], "amount": "1234.00", "currency": "USD", "charges": "SHA", "purpose_code": "GDDS", **extra}


async def test_intermediary_is_validated_stored_and_sent(app_client, init1):
    c = app_client
    acct = await find_account(c, init1, "operating", min_avail="500000")
    payee = await pick_payee(c, init1, "wire_intl", status="active")
    bad = await c.post("/payments", headers=init1, json=_body(acct, payee, intermediary={"name": "Nobody"}))
    assert bad.status_code == 422 and "BIC or ABA" in bad.text or "SWIFT BIC or ABA" in bad.text                                  # one of the two is needed
    assert (await c.post("/payments", headers=init1, json=_body(acct, payee, intermediary={"bic": "NOTABIC"}))).status_code == 422
    assert (await c.post("/payments", headers=init1, json=_body(acct, payee, intermediary={"aba": "12345"}))).status_code == 422
    r = await c.post("/payments", headers=init1, json=_body(acct, payee, intermediary={"bic": "chasus33", "name": "Correspondent Bank", "account": "0012345678"}))
    assert r.status_code == 200, r.text
    pay = r.json()
    assert pay["intermediary"] == {"bic": "CHASUS33", "aba": None, "name": "Correspondent Bank", "account": "0012345678"}
    async with read_session() as s:
        p = await s.get(Payment, pay["id"])
        le = await s.scalar(select(LegalEntity).where(LegalEntity.company_id == p.company_id).limit(1))
        msg = await messages.build(s, p, None, le)
    assert ":56A:CHASUS33" in msg.extra["mt103"] and b"IntrmyAgt1" in msg.content                                                 # in both the SWIFT and the ISO 20022 message
    # editing other fields keeps it; sending an empty one removes it
    p2 = (await c.patch(f"/payments/{pay['id']}", headers=init1, json={"remittance_text": "Invoice 77"})).json()
    assert p2["intermediary"]["bic"] == "CHASUS33"
    p3 = (await c.patch(f"/payments/{pay['id']}", headers=init1, json={"intermediary": {}})).json()
    assert p3["intermediary"] is None
    # only wires may have one
    book = await find_account(c, init1, "operating", min_avail="100")
    r = await c.post("/payments", headers=init1, json={"rail": "ach_credit", "payment_type": "ccd", "payment_subtype": "credit", "debit_account_id": book["id"], "payee_id": payee["id"], "amount": "10", "intermediary": {"bic": "CHASUS33"}})
    assert r.status_code == 422
    await c.delete(f"/payments/{pay['id']}", headers=init1)
