"""FOPS-32..34: test files run the whole pipeline without loading, results go back to the sender, and partner test packs are made without touching the partner's channel."""
from __future__ import annotations

from pathlib import Path

import pytest
from sqlalchemy import func, select

from app.core.db import read_session
from app.fileops import channels, testmode
from app.models.fileops import FileInstance, StagedRecord, TibcoMessage
from app.models.ops import PPException
from tests.conftest import login

SEED = Path(__file__).resolve().parents[1] / "seed" / "files" / "fileops" / "FI-067"


@pytest.fixture(scope="module")
async def h(app_client):
    return await login(app_client, None, "fileops1", staff=True)


def test_detection_rules():
    iface = {"id": "FI-130", "format": "Fixed width"}
    assert testmode.detect(iface, "TEST_ACHAUTH.txt", b"H") == "file name starts with TEST_"
    assert testmode.detect(iface, "test-pay.txt", b"H") == "file name starts with TEST_"
    assert testmode.detect(iface, "ACHAUTH.txt", ("H20261105FI-127  0001T" + " " * 50 + "\n").encode()) == "test flag in the file header"
    assert testmode.detect(iface, "ACHAUTH.txt", ("H20261105FI-127  0001 " + " " * 50 + "\n").encode()) is None
    assert testmode.detect({"id": "x", "format": "BAI2"}, "a.txt", b"01,x") is None
    assert testmode.detect({"id": "x", "format": "BAI2", "test_indicator": {"record": "0", "start": 1, "value": "1"}}, "a.txt", b"01,x") == "test flag in the file header"


async def test_a_test_file_checks_everything_and_loads_nothing(app_client, h):
    c = app_client
    good = (SEED.parent / "FI-129" / "FI-129_good.dat").read_bytes()
    async with read_session() as s:
        before = (await s.scalar(select(func.count()).select_from(PPException)), await s.scalar(select(func.count()).select_from(StagedRecord)))
    r = await c.post("/fileops/interfaces/FI-129/test-file", headers=h, files={"file": ("ACHSTD.dat", good)})
    assert r.status_code == 200, r.text
    run, rep = r.json()["run"], r.json()["report"]
    assert run["sandbox"] is True and run["load_id"] is None and rep["test"] and rep["reason"] == "marked as a test by the sender"
    assert rep["read"] >= 1 and rep["accepted"] == 3 and rep["message"].startswith("Test passed")
    assert (channels.root() / "responses" / rep["response_file"]).read_text().startswith("HFI-129")                      # the host-to-host response file
    async with read_session() as s:
        after = (await s.scalar(select(func.count()).select_from(PPException)), await s.scalar(select(func.count()).select_from(StagedRecord)))
    assert before == after                                                                                                 # nothing reached the domain tables
    # a broken file: reasons come back with record numbers
    bad = await c.post("/fileops/interfaces/FI-067/test-file", headers=h, files={"file": ("TEST_PPEXC02.dat", (SEED / "FI-067_bad_trailer.dat").read_bytes())})
    brep = bad.json()["report"]
    assert brep["reason"] == "marked as a test by the sender" and brep["status"] == "Failed" and brep["message"].startswith("Test failed: ") and "Nothing was loaded" in brep["message"]
    # the same file twice is fine in test mode (no duplicate quarantine), and the results are readable later
    again = await c.post("/fileops/interfaces/FI-129/test-file", headers=h, files={"file": ("ACHSTD.dat", good)})
    assert again.json()["run"]["status"].startswith("Completed")
    rr = await c.get(f"/fileops/runs/{run['id']}/test-results", headers=h)
    assert rr.status_code == 200 and rr.json()["file"] == "ACHSTD.dat"
    assert (await c.get("/fileops/runs/does-not-exist/test-results", headers=h)).status_code == 404
    assert (await c.post("/fileops/interfaces/FI-037/test-file", headers=h, files={"file": ("x.txt", b"x")})).status_code == 422   # outbound interfaces cannot receive
    async with read_session() as s:
        assert not (await s.scalars(select(FileInstance).where(FileInstance.status == "loaded", FileInstance.name == "ACHSTD.dat"))).all()


async def test_partner_test_packs_stay_out_of_the_partner_channel(app_client, h):
    c = app_client
    async with read_session() as s:
        msgs = await s.scalar(select(func.count()).select_from(TibcoMessage))
    for code in ("FI-037", "FI-068", "FI-130", "FI-137", "FI-138"):
        r = await c.post(f"/fileops/interfaces/{code}/test-pack", headers=h)
        assert r.status_code == 200, (code, r.text)
        run = r.json()
        assert run["status"] == "Completed" and run["sandbox"] is True and run["params_json"]["file"].startswith("TEST_"), code
        assert (channels.root() / "test_packs" / code.lower() / run["params_json"]["file"]).exists()
    async with read_session() as s:
        assert await s.scalar(select(func.count()).select_from(TibcoMessage)) == msgs                                     # nothing was put on TIBCO
    assert (await c.post("/fileops/interfaces/FI-067/test-pack", headers=h)).status_code == 422                            # inbound interfaces have no pack
    runs = (await c.get("/fileops/runs", headers=h, params={"sandbox": "true"})).json()
    assert any(x.get("sandbox") for x in (runs.get("items") or runs.get("runs") or []))                                    # shown apart, with a Test badge
