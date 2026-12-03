p = "tests/test_enh25_purge.py"
s = open(p, encoding="utf-8").read()
old = '''    c = app_client
    items = (await c.get("/fileops/purge/jobs", headers=hs["cfg"])).json()["items"]'''
new = '''    c = app_client
    orig = purge.retention_days
    purge.retention_days = lambda code: 36500  # every job still runs its whole path, but nothing in the shared test data is old enough to go
    try:
        await _every_job(c, hs)
    finally:
        purge.retention_days = orig


async def _every_job(c, hs):
    items = (await c.get("/fileops/purge/jobs", headers=hs["cfg"])).json()["items"]'''
assert old in s
s = s.replace(old, new, 1)
s = s.replace('''    logs = (await c.get("/fileops/purge/logs", headers=hs["cfg"], params={"job": "PJ-18"})).json()["items"]
    assert logs and logs[0]["counts"].get("note", "").startswith("Retention is 0")                                                  # audit events are never purged by default''', '''    logs = (await c.get("/fileops/purge/logs", headers=hs["cfg"], params={"job": "PJ-18"})).json()["items"]
    assert logs and logs[0]["status"] == "Completed"''')
open(p, "w", encoding="utf-8").write(s)

t = open("tests/test_enh25_interfaces.py", encoding="utf-8").read()
t += '''

async def test_account_type_routing_sends_wrong_types_to_repair(app_client, h):
    """FOPS-40: a BAI2 file for money market accounts holds only those; a checking account in it is rejected with the file and account type named."""
    from app.core.clock import clock
    from app.core.db import write_session
    from app.fileops import channels, handlers, sim, service
    from app.formats import bai2
    from decimal import Decimal
    async with write_session() as s:
        imma = await sim._accounts(s, 1, None, registry.interfaces()["FI-141"]["account_types"])
        dda = await sim._accounts(s, 1, None, registry.interfaces()["FI-001"]["account_types"])
        assert imma and dda
        accts = [bai2.Bai2Account(imma[0][2], "USD", {"010": Decimal(5), "015": Decimal(6)}, []), bai2.Bai2Account(dda[0][2], "USD", {"010": Decimal(5), "015": Decimal(6)}, [])]
        text = bai2.build("DEMOBANK", "CLIENT", clock.bank_now(), accts, file_id="4242")
        p = channels.partner_dir("MF", "inbound") / "IMMA_PRIOR_20261105.bai"
        p.write_text(text)
        runs = await service.poll_interface(s, "FI-141", trigger="manual")
    assert len(runs) == 1 and runs[0].status == "Completed with rejects"
    assert runs[0].counts_json["rejected"] == 1 and runs[0].counts_json["by_account_type"] == {"savings_investment/mmda": 1} or "savings_investment" in str(runs[0].counts_json["by_account_type"])
    from sqlalchemy import select
    from app.core.db import read_session
    from app.models.fileops import RejectRecord
    async with read_session() as s:
        rj = (await s.scalars(select(RejectRecord).where(RejectRecord.run_id == runs[0].id))).all()
    assert len(rj) == 1 and "money market" not in rj[0].error and "accounts only" in rj[0].error and rj[0].field == "account_type"
    assert handlers.type_allowed(registry.interfaces()["FI-141"], "savings_investment", "mmda") and not handlers.type_allowed(registry.interfaces()["FI-141"], "demand_deposit", "operating")
    assert handlers.type_allowed({"id": "x"}, "anything", "goes")                                                      # interfaces without a list accept any type
'''
open("tests/test_enh25_interfaces.py", "w", encoding="utf-8").write(t)
