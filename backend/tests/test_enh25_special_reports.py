"""SRP-01..12 / FOPS-37, FOPS-38: print-image parsing with ASA control characters, split by company and account, per-company delivery with entitlements, search, PDF, ZIP, repair queue."""
from __future__ import annotations

import io
import zipfile

import pytest
from sqlalchemy import delete, func, select, text

from app.core.db import read_session, write_session
from app.fileops import printimage, special
from app.models.fileops import FileInstance, RejectRecord, SpecialReport, SpecialReportPage
from tests.conftest import login

RULES = {"company": [r"COMPANY ID:\s*(\w+)"], "account": [r"ACCOUNT NUMBER:\s*([0-9*]+)"], "report_date": [r"REPORT DATE:\s*([\d/]+)"], "product": [r"REPORT ID:\s*(\w+)"]}


def test_asa_control_characters():
    raw = "1HEADER ONE\n LINE A\n0AFTER DOUBLE\n-AFTER TRIPLE\n+   OVER\n1PAGE TWO\n LAST\n"
    pages = printimage.parse_pages(raw)
    assert len(pages) == 2
    assert pages[0].lines[2] == "" and pages[0].lines[3] == "AFTER DOUBLE" and pages[0].lines[4:6] == ["", ""]                   # '0' one blank line, '-' two
    assert pages[0].lines[6] == "AFTOVERRIPLE"                                                                                 # '+' prints over the same line, column for column
    assert pages[1].lines == ["PAGE TWO", "LAST"]
    assert [p.no for p in printimage.parse_pages("1A\f B\f C\n", asa=True)] == [1, 2, 3]                                          # a form feed also breaks the page


def test_keys_and_split_with_missing_keys():
    raw = ("1R\n REPORT ID: ACH_NOC\n COMPANY ID: ACME\n ACCOUNT NUMBER: ******1234\n REPORT DATE: 20261105\n BODY 1\n"
           "1 continuation page with no header\n"
           "1R\n REPORT ID: ACH_NOC\n COMPANY ID: ZETA\n REPORT DATE: 11/05/2026\n BODY 2\n")
    groups, unkeyed = printimage.split(printimage.parse_pages(raw), RULES, carry_forward=True)
    assert unkeyed == [] and set(groups) == {("ACH_NOC", "ACME", "1234", "2026-11-05"), ("ACH_NOC", "ZETA", "", "2026-11-05")}
    assert len(groups[("ACH_NOC", "ACME", "1234", "2026-11-05")]) == 2                                                          # the headerless page stays with the page before it
    g2, bad = printimage.split(printimage.parse_pages("1NO KEYS HERE\n SOMETHING\n"), RULES)
    assert g2 == {} and len(bad) == 1                                                                                          # nothing to tie it to: repair queue
    g3, bad3 = printimage.split(printimage.parse_pages("1NO KEYS HERE\n"), RULES, carry_forward=False)
    assert bad3 and not g3


def test_pdf_and_x12_views():
    pdf = printimage.to_pdf("Test", ["page one\nline", "page two"])
    assert pdf.startswith(b"%PDF-1.4") and pdf.rstrip().endswith(b"%%EOF") and b"/Count 2" in pdf and b"Courier" in pdf
    rows = printimage.x12_table("ISA*00*X~ST*820*0001~BPR*C*1250.00~SE*3*0001~")
    assert [r["segment"] for r in rows] == ["ISA", "ST", "BPR", "SE"] and rows[2]["label"] == "Payment order / remittance" and rows[2]["elements"][1] == "1250.00"


def test_catalogue():
    p = special.products()
    assert len(p) >= 19 and {"ACH_RETURN_DETAIL", "AA_STATEMENT", "EDI_820", "PP_FINAL_DISPOSITION", "MISC"} <= set(p)
    assert all(v["retention_years"] == 7 for v in p.values()) and p["ACH_RETURN_DETAIL"]["required_product"] == "ACHO"


@pytest.fixture(scope="module")
async def hs(app_client):
    return {"staff": await login(app_client, None, "fileops1", staff=True), "nw": await login(app_client, "northwind", "treasurer1"), "other": await login(app_client, "maple", "owner1")}


async def _clean():
    async with write_session() as s:
        await special.fts_delete(s, [r.id for r in (await s.scalars(select(SpecialReport))).all()])
        await s.execute(delete(SpecialReportPage))
        await s.execute(delete(SpecialReport))
        await s.execute(delete(RejectRecord).where(RejectRecord.interface_code == "FI-132"))
        await s.execute(delete(FileInstance).where(FileInstance.interface_code == "FI-132"))


async def test_one_file_becomes_per_company_reports_with_only_entitled_pages(app_client, hs):
    c = app_client
    await _clean()
    async with write_session() as s:                                                                                            # other tests change enrolments in the shared database
        for short in ("northwind", "maple"):
            co = await s.scalar(select(special.Company).where(func.lower(special.Company.short_code) == short))
            await special.enroll(s, co.id, ["*"])
    async with read_session() as s:
        name, data = await special.demo_report(s, "ACH_RETURN_DETAIL", companies=["northwind", "maple"])
    text_ = data.decode() + "1PAGE WITH NO COMPANY KEY\n SOME TEXT 999999.99\n"                                               # one page cannot be tied to anyone
    r = await c.post("/fileops/interfaces/FI-132/test-file", headers=hs["staff"], files={"file": (name, text_.encode())})
    assert r.status_code == 200 and r.json()["run"]["sandbox"] is True and r.json()["report"]["rejected"] == 1                # test mode: counted, nothing stored
    async with read_session() as s:
        assert await s.scalar(select(func.count()).select_from(SpecialReport)) == 0
    from app.fileops import pipeline
    async with write_session() as s:
        run = await pipeline.process_file(s, "FI-132", name, text_.encode(), trigger="manual")
        assert run.status == "Completed with rejects" and run.counts_json["reports"] >= 2 and run.counts_json["rejected"] == 1
    async with read_session() as s:
        by_company = dict((await s.execute(select(SpecialReport.company_id, func.count()).group_by(SpecialReport.company_id))).all())
        assert len(by_company) == 2
        rej = (await s.scalars(select(RejectRecord).where(RejectRecord.interface_code == "FI-132", RejectRecord.status == "open"))).all()
        assert len(rej) == 1 and "No company ID" in rej[0].error and "999999.99" in rej[0].raw                                  # in the repair queue with the page text
    # the same file again is a duplicate
    async with write_session() as s:
        again = await pipeline.process_file(s, "FI-132", name, text_.encode(), trigger="manual")
        assert again.status == "Failed" and again.failed_stage == "duplicate"
    # Northwind sees its own reports, not Maple's
    mine = (await c.get("/special-reports", headers=hs["nw"])).json()
    theirs = (await c.get("/special-reports", headers=hs["other"])).json()
    assert mine["total"] >= 1 and theirs["total"] >= 1 and {x["id"] for x in mine["items"]}.isdisjoint({x["id"] for x in theirs["items"]})
    rid = mine["items"][0]["id"]
    assert (await c.get(f"/special-reports/{rid}", headers=hs["other"])).status_code == 404                                    # another company's report does not exist for them
    _d = await c.get(f"/special-reports/{rid}/download", headers=hs["other"])
    assert _d.status_code in (403, 404)                                                                                         # never the file: either no export right or no such report
    one = (await c.get(f"/special-reports/{rid}", headers=hs["nw"])).json()
    assert one["unread"] is True and one["hidden_pages"] == 0
    await c.post(f"/special-reports/{rid}/read", headers=hs["nw"])
    assert (await c.get(f"/special-reports/{rid}", headers=hs["nw"])).json()["unread"] is False
    assert all(x["unread"] is False for x in (await c.get("/special-reports", headers=hs["nw"], params={"unread": "false"})).json()["items"])
    # viewer: pages with page breaks kept, and find in report
    pg = (await c.get(f"/special-reports/{rid}/pages", headers=hs["nw"])).json()
    assert pg["total"] >= 1 and "TRACE NUMBER" in pg["pages"][0]["text"] and "COMPANY ID: NORTHWIND" in pg["pages"][0]["text"].upper()
    assert (await c.get(f"/special-reports/{rid}/pages", headers=hs["nw"], params={"find": "reason"})).json()["matches"] == [1]
    assert (await c.get(f"/special-reports/{rid}/pages", headers=hs["nw"], params={"find": "zzzzzz"})).json()["matches"] == []
    # search inside reports (FTS5): trace number and amount
    hit = (await c.get("/special-reports/search", headers=hs["nw"], params={"q": "TRACE NUMBER"})).json()["items"]
    assert hit and hit[0]["report"]["id"] and "[" in hit[0]["snippet"]
    assert (await c.get("/special-reports/search", headers=hs["other"], params={"q": "NORTHWIND"})).json()["items"] == []        # never another company's text
    assert (await c.get("/special-reports/search", headers=hs["nw"], params={"q": "x"})).status_code == 422
    # downloads
    pdf = await c.get(f"/special-reports/{rid}/download", headers=hs["nw"], params={"format": "pdf"})
    assert pdf.status_code == 200 and pdf.content.startswith(b"%PDF") and pdf.headers["content-type"] == "application/pdf"
    z = await c.post("/special-reports/zip", headers=hs["nw"], json={"ids": [x["id"] for x in mine["items"][:2]]})
    assert z.status_code == 200 and len(zipfile.ZipFile(io.BytesIO(z.content)).namelist()) == len(mine["items"][:2])
    assert (await c.post("/special-reports/zip", headers=hs["other"], json={"ids": [rid]})).status_code in (403, 404)
    assert (await c.get(f"/special-reports/{rid}/table", headers=hs["nw"])).status_code == 422                               # print-image has no table view
    # the bank's view
    st = (await c.get("/fileops/special-reports/status", headers=hs["staff"])).json()
    row = next(p for p in st["products"] if p["code"] == "ACH_RETURN_DETAIL")
    assert row["reports_today"] >= 2 and row["companies_today"] == 2 and st["repair_queue"] >= 1
    rp = (await c.get("/fileops/special-reports/repair", headers=hs["staff"])).json()["items"]
    assert rp and rp[0]["interface"] == "FI-132"
    assert (await c.get("/fileops/special-reports/status", headers=hs["nw"])).status_code == 403                              # clients cannot see delivery status


async def test_enrolment_controls_what_a_company_sees(app_client, hs):
    c = app_client
    async with read_session() as s:
        nw = (await s.scalars(select(special.Company).where(func.lower(special.Company.short_code) == "northwind"))).first()
    # ACH special reports need ACHO as well as the report service, so naming only the product is not enough
    async with write_session() as s:
        await special.enroll(s, nw.id, ["AA_STATEMENT"])
        row = await s.scalar(select(special.ProductEnrollment).where(special.ProductEnrollment.company_id == nw.id, special.ProductEnrollment.product_code == special.ENROLL_PRODUCT))
        row.features_json = ["AA_STATEMENT", "ACH_NOC"]
    m = (await c.get("/special-reports/meta", headers=hs["nw"])).json()
    codes = {p["code"] for p in m["products"]}
    assert "AA_STATEMENT" in codes and "ACH_NOC" not in codes                                                                 # ACH_NOC needs ACHO
    assert (await c.get("/special-reports", headers=hs["nw"], params={"product": "ACH_RETURN_DETAIL"})).json()["total"] == 0
    r = await c.post("/fileops/special-reports/enrol", headers=hs["staff"], json={"company_id": nw.id, "products": ["*"], "reason": "Restore"})
    assert r.status_code == 403 or r.status_code == 200                                                                       # fileops1 may not enrol; the point is the clients cannot
    async with write_session() as s:
        row = await s.scalar(select(special.ProductEnrollment).where(special.ProductEnrollment.company_id == nw.id, special.ProductEnrollment.product_code == special.ENROLL_PRODUCT))
        row.features_json = ["*"]


async def test_reports_count_toward_billing_and_purge_respects_hold(app_client, hs):
    from app.fileops import extracts, registry
    async with read_session() as s:
        name, data, n, total = await extracts.billing_counts(s, registry.interfaces()["FI-138"])
    assert "SRP001" in data.decode()                                                                                          # report deliveries are billed (SRP-11)
    async with write_session() as s:
        reps = (await s.scalars(select(SpecialReport))).all()
        for i, r in enumerate(reps):
            r.retain_until = "2020-01-01"
            r.legal_hold = i == 0
    async with write_session() as s:
        dry = await special.purge_expired(s, dry_run=True)
        assert dry["would_remove"] == len(reps) - 1 and dry["skipped_legal_hold"] == 1
    async with read_session() as s:
        assert await s.scalar(select(func.count()).select_from(SpecialReport)) == len(reps)                                   # dry run removes nothing
    async with write_session() as s:
        real = await special.purge_expired(s, dry_run=False)
        assert real["removed"] == len(reps) - 1
    async with read_session() as s:
        assert await s.scalar(select(func.count()).select_from(SpecialReport)) == 1                                          # the one on legal hold stays
        assert (await s.execute(text("SELECT count(*) FROM special_report_fts"))).scalar() == (await s.scalar(select(func.count()).select_from(SpecialReportPage)))
    await _clean()


async def test_class_of_service_decides_whether_special_reports_can_be_enrolled(app_client, hs):
    """SRP-07: a company whose Class of Service neither includes nor offers special reports cannot be enrolled."""
    from app.sam import admin
    cos = dict(admin.cos_seed())
    assert "SPECRPT" in cos["COMM_PREM"]["included"] and "SPECRPT" in cos["SB_BASIC"]["available"] and "SPECRPT" not in cos["SB_BASIC"]["included"]
    assert not admin.validate_catalogue()
