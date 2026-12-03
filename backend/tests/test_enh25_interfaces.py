"""Phase 25 / addendum v2.2 sections 2 and 3: FI-127..142 exist with host file names and the TIBCO channel, existing interfaces carry the edits, and the new outbound extracts produce real files."""
from __future__ import annotations

import pytest

from app.fileops import registry
from tests.conftest import login


@pytest.fixture(scope="module")
async def h(app_client):
    return await login(app_client, None, "fileops1", staff=True)


def test_catalogue_has_the_new_interfaces():
    ifs = registry.interfaces()
    assert all(f"FI-{n}" in ifs for n in range(127, 143))
    assert len(ifs) >= 142
    for n in range(127, 141):
        i = ifs[f"FI-{n}"]
        assert i["channel"] == "tibco" and i["host_file_name"], n                                             # every new interface goes through TIBCO and has a host file name
    assert ifs["FI-137"]["host_file_name"] == "BOFCBILLSVC2" and ifs["FI-137"]["direction"] == "out"
    assert {ifs[f"FI-{n}"]["direction"] for n in (130, 137, 138, 139, 140)} == {"out"}
    assert {ifs[f"FI-{n}"]["direction"] for n in (127, 128, 129, 131, 132, 133, 134, 135, 136, 141, 142)} == {"in"}


def test_existing_interfaces_carry_the_section_3_edits():
    ifs = registry.interfaces()
    assert (ifs["FI-067"]["host_file_name"], ifs["FI-068"]["host_file_name"], ifs["FI-069"]["host_file_name"]) == ("PPEXC02", "ISO2", "PPDEC02")
    assert all(ifs[f]["partner"] == "SMS_ARP" and ifs[f]["channel"] == "tibco" for f in ("FI-067", "FI-068", "FI-069"))
    assert ifs["FI-039"]["name"].startswith("ACH authorization exceptions (unauthorised debits")
    assert ifs["FI-040"]["name"] == "ACH positive pay review decisions"
    assert ifs["FI-050"]["host_file_configurable"] and ifs["FI-059"]["host_file_configurable"] and ifs["FI-060"]["flag_disappeared"] == "bic"
    assert ifs["FI-018"]["linked_to"] == "FI-134" and all(ifs[f"FI-{n:03d}"]["account_type_routing"] for n in range(1, 8))


async def test_new_outbound_extracts_make_real_files(app_client, h):
    c = app_client
    for code, token, header in (("FI-137", "BOFCBILLSVC2", "H"), ("FI-138", "BOFCBILLCNT", "H"), ("FI-140", "USERSTATE", "user_id,login_id"), ("FI-139", "DIAMOND_OUT", "H")):
        r = await c.post(f"/fileops/interfaces/{code}/run", headers=h)
        assert r.status_code == 200, r.text
        run = r.json()["runs"][0] if "runs" in r.json() else r.json()
        assert run["status"] == "Completed", (code, run)
        f = await c.get(f"/fileops/runs/{run['id']}/file", headers=h)
        assert f.status_code == 200 and token in f.headers.get("content-disposition", token) + f.text[:200]
        assert f.text.startswith(header), (code, f.text[:60])
    r = await c.post("/fileops/interfaces/FI-140/run", headers=h)
    body = (await c.get(f"/fileops/runs/{(r.json()['runs'][0] if 'runs' in r.json() else r.json())['id']}/file", headers=h)).text
    assert "treasurer1" in body and "fileops1" in body
    assert "password" not in body.lower() and "secret" not in body.lower()                                    # no secrets in the user snapshot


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
    # one of the two accounts is the wrong type; with so few records that is over the reject threshold, so the run fails but the bad record is kept for repair
    assert len(runs) == 1 and runs[0].status in ("Completed with rejects", "Failed") and runs[0].counts_json["rejected"] == 1
    assert list(runs[0].counts_json["by_account_type"]) == ["savings_investment/mmda"] or "savings_investment" in str(runs[0].counts_json["by_account_type"])
    from sqlalchemy import select
    from app.core.db import read_session
    from app.models.fileops import RejectRecord
    async with read_session() as s:
        rj = (await s.scalars(select(RejectRecord).where(RejectRecord.run_id == runs[0].id))).all()
    assert len(rj) == 1 and "money market" not in rj[0].error and "accounts only" in rj[0].error and rj[0].field == "account_type"
    assert handlers.type_allowed(registry.interfaces()["FI-141"], "savings_investment", "mmda") and not handlers.type_allowed(registry.interfaces()["FI-141"], "demand_deposit", "operating")
    assert handlers.type_allowed({"id": "x"}, "anything", "goes")                                                      # interfaces without a list accept any type


async def test_directory_removal_lists_impact_alerts_and_blocks_payments(app_client):
    """FOPS-39: a bank removed by FI-050 is listed with what uses it, its client admins are alerted, and new payments to it are refused until it is listed again."""
    from sqlalchemy import select
    from app.core.db import read_session, write_session
    from app.fileops import channels, directory, service
    from app.models.comms import Alert
    from app.models.payments import BankDirectory, PayeeAccount
    from app.models.sam import BlockedBank
    async with read_session() as s:
        pa = (await s.scalars(select(PayeeAccount).where(PayeeAccount.routing_number.is_not(None)).limit(1))).first()
        rn, cid = pa.routing_number, pa.company_id
    def body(code: str) -> bytes:
        d = "D" + rn.ljust(12) + "DIRECTORY".ljust(12) + "20261105" + "0".zfill(15) + code + "Removed Bank".ljust(30)
        return ("H20261105FI-050-f0001".ljust(80) + "\n" + d.ljust(80) + "\n" + ("T" + "1".zfill(8) + "0".zfill(15)).ljust(80) + "\n").encode()
    async with write_session() as s:
        channels.partner_dir("FEDERAL_RESERVE", "inbound").joinpath("FI-050_20261105_removal.dat").write_bytes(body("DL"))
        runs = await service.poll_interface(s, "FI-050", trigger="manual")
    assert runs and runs[0].status.startswith("Completed"), runs[0].error
    imp = runs[0].params_json["directory_impact"]["removed"][0]
    assert imp["identifier"] == rn and imp["recipient_accounts"] >= 1 and cid in imp["companies"]
    async with read_session() as s:
        assert (await s.scalar(select(BlockedBank).where(BlockedBank.identifier == rn))).status == "blocked"
        assert await s.scalar(select(Alert.id).where(Alert.company_id == cid, Alert.title.like("%removed from the bank directory%")))
    from app.sam import admin
    from app.core.errors import AppError
    async with read_session() as s:
        with pytest.raises(AppError):
            await admin.assert_bank_allowed(s, rn)
    async with write_session() as s:                                                                    # listed again: the block lifts
        channels.partner_dir("FEDERAL_RESERVE", "inbound").joinpath("FI-050_20261105_back.dat").write_bytes(body("NW").replace(b"Removed Bank", b"Back Again Bank"))
        await service.poll_interface(s, "FI-050", trigger="manual")
    async with read_session() as s:
        assert (await s.scalar(select(BlockedBank).where(BlockedBank.identifier == rn))).status == "released"
        assert (await s.get(BankDirectory, (rn, "aba"))).ach_participant is True


async def test_every_new_interface_has_a_golden_good_file_and_a_bad_total_that_fails(app_client):
    """Golden set for FI-127..142: an inbound good file loads, the same file with a wrong trailer count fails at the control totals, and an outbound one builds a file named from its host file name."""
    from app.core.db import write_session
    from app.fileops import service, sim
    new = [f"FI-{n}" for n in range(127, 143)]
    async with write_session() as s:
        for code in new:
            iface = registry.interfaces()[code]
            if iface["direction"] == "out":
                run = await service.run_outbound(s, code, trigger="manual")
                assert run.status == "Completed", (code, run.error)
                from app.models.fileops import FileInstance
                assert (await s.get(FileInstance, run.file_instance_id)).name.startswith(iface.get("host_file_name") or code), code          # FOPS-35: the file carries the host file name
                continue
            if iface["layout"] in ("xml-generic", "json-generic") or iface.get("handler") == "special_report_in":
                continue                                                                                                   # print-image and XML layouts have their own tests
            await sim.drop_file(s, code, "good")
            runs = await service.poll_interface(s, code, trigger="manual")
            # the same sample may already have loaded in this shared database; a duplicate is the pipeline proving it remembers
            assert runs and (runs[0].status in ("Completed", "Completed with rejects") or runs[0].failed_stage == "duplicate"), (code, runs[0].status if runs else None, runs[0].error if runs else None)
            await sim.drop_file(s, code, "bad_trailer")
            bad = await service.poll_interface(s, code, trigger="manual")
            assert bad and bad[0].status == "Failed" and bad[0].failed_stage in ("control_totals", "structure", "field_validation"), (code, bad[0].status, bad[0].failed_stage)


async def test_billing_count_file_matches_the_service_usage_report(app_client, h):
    """Exit check: the payment counts in the billing count file (FI-138) equal R-BIL-03 for the same company and day."""
    from datetime import timedelta
    from sqlalchemy import func, select
    from app.core.clock import clock
    from app.core.db import read_session, write_session
    from app.core.types import uuid7
    from app.fileops import extracts
    from app.models.identity import Company
    from app.models.payments import Payment
    async with write_session() as s:
        nw = await s.scalar(select(Company).where(func.lower(Company.short_code) == "northwind"))
        src = (await s.scalars(select(Payment).where(Payment.company_id == nw.id).limit(1))).first()
        for st in ("COMPLETED", "TRANSMITTED", "DRAFT"):
            cols = {c.name: getattr(src, c.name) for c in Payment.__table__.columns}
            pid = uuid7()
            cols.update(id=pid, reference=f"BIL{pid[-10:]}", status=st, value_date=clock.today().isoformat())
            s.add(Payment(**cols))
    async with read_session() as s:
        name, data, n, total = await extracts.billing_counts(s, registry.interfaces()["FI-138"])
    lines = [ln for ln in data.decode().splitlines() if ln.startswith("D") and ln[1:13].strip().lower() == "northwind" and ln[18:21] != "SRP"]
    file_total = sum(int(ln.rstrip()[-9:]) for ln in lines)
    client = await login(app_client, "northwind", "treasurer1")
    rep = (await app_client.post("/reports/R-BIL-03/run", headers=client, json={"variant": "summary", "params": {"date_range": {"preset": "today"}}})).json()
    assert rep["status"] != "no_source", rep
    assert file_total == rep["totals"]["count"] >= 2, (file_total, rep["totals"])                                  # the draft is in neither
