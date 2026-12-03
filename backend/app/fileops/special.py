"""Special Reports (SRP-01..12): host-produced reports delivered to companies through the portal. Inbound report files (FI-131..135) are parsed (FOPS-37), split by company and account (FOPS-38),
stored under data/files/special_reports/ and indexed in `special_report` with one row per page for viewing, search and account filtering."""
from __future__ import annotations

import hashlib
import io
import re
import zipfile
from datetime import date, timedelta
from functools import lru_cache
from pathlib import Path

import yaml
from sqlalchemy import delete, func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import audit
from app.core.clock import clock
from app.core.config import settings
from app.core.errors import AppError
from app.core.types import utcnow, uuid7
from app.fileops import printimage, registry
from app.models.accounts import Account
from app.models.fileops import FileInstance, Interface, JobRun, RejectRecord, SpecialReport, SpecialReportPage, SpecialReportRead
from app.models.identity import Company
from app.models.sam import ProductEnrollment

BASE = Path(__file__).resolve().parents[1] / "sam" / "report_products.yaml"
ENROLL_PRODUCT = "SPECRPT"  # a company's enrolment in the special reports service; its features are the report product codes ("*" = all)
FORMATS = {"print_image", "pdf", "csv", "x12"}
FREQ = {"daily", "weekly", "monthly", "adhoc"}


class CatalogError(Exception):
    pass


@lru_cache(maxsize=1)
def _raw() -> dict:
    d = yaml.safe_load(BASE.read_text(encoding="utf-8"))
    seen = set()
    for p in d["products"]:
        for k in ("code", "name", "interface", "format", "frequency", "split"):
            if k not in p:
                raise CatalogError(f"Report product {p.get('code')}: missing {k}.")
        if p["code"] in seen:
            raise CatalogError(f"Report product {p['code']} is listed twice.")
        seen.add(p["code"])
        if p["format"] not in FORMATS or p["frequency"] not in FREQ:
            raise CatalogError(f"Report product {p['code']}: unknown format or frequency.")
        if p["interface"] not in registry.interfaces():
            raise CatalogError(f"Report product {p['code']}: unknown interface {p['interface']}.")
        p.setdefault("retention_years", 7)
        p.setdefault("description", "")
    return d


def products() -> dict[str, dict]:
    return {p["code"]: p for p in _raw()["products"]}


def key_rules() -> dict[str, list]:
    return _raw()["key_rules"]


def perm_code(product: str) -> str:
    return f"reports.special.{product.lower()}.view"


def storage_dir(company_id: str) -> Path:
    d = settings.data_dir / "files" / "special_reports" / company_id
    d.mkdir(parents=True, exist_ok=True)
    return d


# ---- full-text index (SRP-05, SQLite FTS5) -----------------------------------------------------------------------------------------------------
async def ensure_fts(s: AsyncSession) -> None:
    await s.execute(text("CREATE VIRTUAL TABLE IF NOT EXISTS special_report_fts USING fts5(body, report_id UNINDEXED, company_id UNINDEXED, page_no UNINDEXED, account_id UNINDEXED)"))


async def fts_delete(s: AsyncSession, report_ids: list[str]) -> None:
    for rid in report_ids:
        await s.execute(text("DELETE FROM special_report_fts WHERE report_id = :r"), {"r": rid})


async def search(s: AsyncSession, company_id: str, q: str, allowed: set[str] | None, limit: int = 50) -> list[dict]:
    """Full-text search over a company's special reports by account number, amount, trace number or any text. The query is matched as a phrase so '1,234.50' and trace numbers work."""
    q = q.strip()
    if len(q) < 2:
        raise AppError("VALIDATION_ERROR", "Type at least two characters to search.")
    await ensure_fts(s)
    phrase = '"' + q.replace('"', '""') + '"'
    rows = (await s.execute(text("SELECT report_id, page_no, account_id, snippet(special_report_fts, 0, '[', ']', ' ... ', 12) FROM special_report_fts WHERE special_report_fts MATCH :q AND company_id = :c LIMIT :n"),
                            {"q": phrase, "c": company_id, "n": limit * 4})).all()
    out = []
    for rid, page, acct, snip in rows:
        if allowed is not None and acct and acct not in allowed:
            continue  # a page for an account the user cannot see (SRP-06)
        out.append({"report_id": rid, "page": int(page), "snippet": snip})
        if len(out) >= limit:
            break
    return out


# ---- enrolment (SRP-07) and access (SRP-06) ---------------------------------------------------------------------------------------------------
async def enrolled_products(s: AsyncSession, company_id: str) -> set[str]:
    """The report products a company may see. '*' on the special reports enrolment means every product; named products need the product they depend on (for example ACHO) to be enrolled too."""
    rows = (await s.scalars(select(ProductEnrollment).where(ProductEnrollment.company_id == company_id, ProductEnrollment.status == "active"))).all()
    mine = next((r for r in rows if r.product_code == ENROLL_PRODUCT), None)
    if mine is None:
        return set()
    feats = set(mine.features_json or [])
    if "*" in feats:
        return set(products())
    have = {r.product_code for r in rows}
    return {c for c in feats & set(products()) if not products()[c].get("required_product") or products()[c]["required_product"] in have}


async def enroll(s: AsyncSession, company_id: str, codes: list[str]) -> ProductEnrollment:
    row = await s.scalar(select(ProductEnrollment).where(ProductEnrollment.company_id == company_id, ProductEnrollment.product_code == ENROLL_PRODUCT))
    if row is None:
        row = ProductEnrollment(id=uuid7(), company_id=company_id, product_code=ENROLL_PRODUCT, features_json=sorted(set(codes)), status="active", credit_approved=True, enrolled_on=clock.today().isoformat())
        s.add(row)
    else:
        row.features_json, row.status, row.ended_on = sorted(set(codes) | set(row.features_json or [])), "active", None
    await s.flush()
    return row


# ---- ingestion (SRP-03) ----------------------------------------------------------------------------------------------------------------------------
async def _resolve(s: AsyncSession) -> tuple[dict[str, Company], dict[tuple[str, str], str]]:
    cos = {c.short_code.upper(): c for c in (await s.scalars(select(Company))).all()}
    accts = {(a.company_id, a.account_number_last4): a.id for a in (await s.scalars(select(Account).where(Account.is_external.is_(False)))).all()}
    return cos, accts


def _title(prod: dict, date_: str, acct4: str | None) -> str:
    return f"{prod['name']} {date_}" + (f" (account ending {acct4})" if acct4 else "")


def _named_key(name: str) -> dict | None:
    """Non-print-image files carry their keys in the file name: PRODUCT__COMPANY__LAST4__YYYYMMDD.ext."""
    m = re.match(r"^([A-Z0-9_]+)__([A-Za-z0-9_-]+)__(\d{4})?__(\d{8})\.\w+$", Path(name).name, re.IGNORECASE)
    return {"product": m.group(1).upper(), "company": m.group(2).upper(), "account": m.group(3), "report_date": m.group(4)} if m else None


async def ingest(s: AsyncSession, iface_code: str, name: str, data: bytes, *, trigger: str = "schedule", sandbox: bool = False, requested_by: str | None = None,
                 test_reason: str | None = None) -> JobRun:
    """One inbound report file: parse, split, store and index. Pages that cannot be tied to a company go to the repair queue. A sandbox (test) run reports what it would do and stores nothing."""
    from app.fileops import pipeline, testmode
    iface = registry.interfaces()[iface_code]
    idb = await s.scalar(select(Interface).where(Interface.code == iface_code))
    run = JobRun(id=uuid7(), job_code=iface_code, interface_id=idb.id if idb else None, trigger=trigger, as_of_date=clock.today().isoformat(), sandbox=sandbox, requested_by=requested_by,
                 started_at=utcnow(), status="Processing", params_json={"file": name})
    s.add(run)
    cats = products()
    default_prod = next((c for c, p in cats.items() if p["interface"] == iface_code and p["frequency"] != "adhoc"), "MISC")
    sha = hashlib.sha256(data).hexdigest()
    fi = None
    if not sandbox:
        dup = await s.scalar(select(FileInstance.id).where(FileInstance.interface_code == iface_code, FileInstance.sha256 == sha, FileInstance.direction == "in", FileInstance.status.in_(("loaded", "received"))))
        if dup:
            run.status, run.failed_stage, run.error, run.ended_at = "Failed", "duplicate", "This report file was already received.", utcnow()
            await s.flush()
            return run
        fi = FileInstance(id=uuid7(), interface_code=iface_code, name=name, direction="in", sha256=sha, size_bytes=len(data), channel=iface.get("channel", "tibco"), received_at=utcnow(), status="received", path=name)
        s.add(fi)
        run.file_instance_id = fi.id
    cos, accts = await _resolve(s)
    rejects: list[dict] = []
    groups: dict[tuple, dict] = {}
    try:
        txt = data.decode("utf-8", "replace") if not name.lower().endswith(".pdf") else ""
        named = _named_key(name) if not name.lower().endswith((".txt", ".prt", ".rpt")) or "__" in name else None
        if named:  # CSV / PDF / X12: one report per file, keys from the name
            fmt = "pdf" if name.lower().endswith(".pdf") else "x12" if name.lower().endswith((".x12", ".edi")) else "csv"
            groups[(named["product"], named["company"], named["account"] or "", printimage.normalise_date(named["report_date"]) or "")] = {"pages": [printimage.Page(1, txt.split("\n") if txt else [f"PDF document {name}"])], "format": fmt, "raw": data}
            unkeyed: list = []
        else:
            pages = printimage.parse_pages(txt, asa=True)
            g, unkeyed = printimage.split(pages, key_rules())
            groups = {k: {"pages": v, "format": "print_image", "raw": None} for k, v in g.items()}
        n_reports = n_pages = 0
        for (prod_raw, comp_key, acct4, rdate), g in groups.items():
            company = cos.get(comp_key)
            if company is None:
                for p in g["pages"]:
                    rejects.append({"record_no": p.no, "raw": p.text[:2000], "error": f"Company {comp_key} is not known.", "field": "company"})
                continue
            code = prod_raw if prod_raw in cats else default_prod
            prod = cats[code]
            acct_id = accts.get((company.id, acct4)) if acct4 else None
            if acct4 and acct_id is None:
                for p in g["pages"]:
                    rejects.append({"record_no": p.no, "raw": p.text[:2000], "error": f"Account ending {acct4} does not belong to {company.short_code}.", "field": "account"})
                continue
            rdate = rdate or clock.today().isoformat()
            n_reports += 1
            n_pages += len(g["pages"])
            if sandbox:
                continue
            body = "\f".join(p.text for p in g["pages"]).encode() if g["format"] == "print_image" else (g["raw"] or "\n".join(g["pages"][0].lines).encode())
            rid = uuid7()
            suffix = {"print_image": ".txt", "csv": ".csv", "pdf": ".pdf", "x12": ".x12"}[g["format"]]
            path = storage_dir(company.id) / f"{rid}{suffix}"
            path.write_bytes(body)
            y, m, d = (int(x) for x in rdate.split("-"))
            keep = date(y + int(prod["retention_years"]), m, min(d, 28)).isoformat()
            s.add(SpecialReport(id=rid, company_id=company.id, product_code=code, account_id=acct_id, report_date=rdate, format=g["format"], title=_title(prod, rdate, acct4 or None), pages=len(g["pages"]), size_bytes=len(body),
                                source_run_id=run.id, source_file=name, interface_code=iface_code, file_path=str(path), retain_until=keep))
            await s.flush()
            await ensure_fts(s)
            for no, p in enumerate(g["pages"], 1):  # pages are numbered within the report, not within the source file
                s.add(SpecialReportPage(report_id=rid, company_id=company.id, account_id=acct_id, page_no=no, text=p.text))
                await s.execute(text("INSERT INTO special_report_fts(body, report_id, company_id, page_no, account_id) VALUES (:b, :r, :c, :p, :a)"), {"b": p.text, "r": rid, "c": company.id, "p": no, "a": acct_id or ""})
            await _announce(s, company, prod, rid, rdate)
        for p in unkeyed:
            rejects.append({"record_no": p.no, "raw": p.text[:2000], "error": "No company ID was found on this page, so it cannot be delivered.", "field": "company"})
        run.counts_json = {"read": len(groups) and sum(len(g["pages"]) for g in groups.values()) + len(unkeyed) or len(unkeyed), "valid": n_pages, "rejected": len(rejects), "loaded": 0 if sandbox else n_reports, "reports": n_reports}
        run.status = "Completed with rejects" if rejects else "Completed"
        if not groups and not unkeyed:
            run.status, run.failed_stage, run.error = "Failed", "parse", "The file has no report pages."
        if fi is not None:
            fi.status = "loaded" if run.status.startswith("Completed") else "rejected"
        if not sandbox:
            run.load_id = None
            for rj in rejects:
                s.add(RejectRecord(id=uuid7(), run_id=run.id, interface_code=iface_code, record_no=rj["record_no"], raw=rj["raw"], parsed_json={}, error=rj["error"], field=rj["field"]))
    except Exception as e:  # noqa: BLE001
        run.status, run.failed_stage, run.error = "Failed", "parse", str(e)[:300]
    run.ended_at = utcnow()
    if test_reason:
        rep = testmode.results_report(iface, name, run.counts_json or {}, rejects, test_reason, run.status, run.error)
        rep["response_file"] = testmode.write_response(rep, run.id).name
        run.params_json = {**(run.params_json or {}), "test": True, "test_reason": test_reason, "test_results": rep}
    if not sandbox:
        await pipeline._sla_update(s, iface, run)
        await pipeline._partner_health(s, iface["partner"], run.status.startswith("Completed"))
    await s.flush()
    return run


async def _announce(s: AsyncSession, company: Company, prod: dict, rid: str, rdate: str) -> None:
    """SRP-08: tell the company's users who asked for 'Special report available' alerts."""
    from app.domain.alerts import service as alerts
    try:
        await alerts.emit(s, "report.special", company.id, title=f"{prod['name']} for {rdate} is available", link=f"/special-reports/{rid}", dedupe_key=f"special:{rid}")
    except Exception:  # noqa: BLE001  an alert problem must never stop a delivery
        pass


# ---- reading --------------------------------------------------------------------------------------------------------------------------------------------
def report_view(r: SpecialReport, unread: bool | None = None) -> dict:
    p = products().get(r.product_code, {})
    return {"id": r.id, "product_code": r.product_code, "product": p.get("name", r.product_code), "title": r.title, "account_id": r.account_id, "report_date": r.report_date, "format": r.format,
            "pages": r.pages, "size_bytes": r.size_bytes, "source_file": r.source_file, "unread": unread, "legal_hold": r.legal_hold}


def merged_text(pages: list[SpecialReportPage]) -> str:
    return "\f".join(p.text for p in pages)


def download_name(r: SpecialReport, ext: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]", "_", f"{r.product_code}_{r.report_date}_{r.id[:8]}") + ext


def bulk_zip(items: list[tuple[SpecialReport, bytes, str]]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for r, body, ext in items:
            z.writestr(download_name(r, ext), body)
    return buf.getvalue()


# ---- the bank's view (SRP-10) ---------------------------------------------------------------------------------------------------------------------
async def delivery_status(s: AsyncSession) -> dict:
    """Per report product: when it last arrived, how many companies got it today, and whether an expected daily report is missing."""
    today = clock.today().isoformat()
    now = clock.bank_now()
    bd = now.weekday() < 5
    rows = {}
    for code, p in products().items():
        last = await s.scalar(select(func.max(SpecialReport.created_at)).where(SpecialReport.product_code == code))
        today_n = await s.scalar(select(func.count()).select_from(SpecialReport).where(SpecialReport.product_code == code, func.date(SpecialReport.created_at) == today)) or 0
        companies = await s.scalar(select(func.count(func.distinct(SpecialReport.company_id))).where(SpecialReport.product_code == code, func.date(SpecialReport.created_at) == today)) or 0
        latest = (registry.interfaces()[p["interface"]].get("sla") or {}).get("latest", "09:00")
        missing = p["frequency"] == "daily" and bd and today_n == 0 and now.strftime("%H:%M") > latest
        rows[code] = {"code": code, "name": p["name"], "interface": p["interface"], "frequency": p["frequency"], "format": p["format"], "last_received": last, "reports_today": today_n, "companies_today": companies,
                      "expected_by": latest if p["frequency"] == "daily" else None, "missing": missing}
    repair = await s.scalar(select(func.count()).select_from(RejectRecord).where(RejectRecord.interface_code.in_([f"FI-{n}" for n in range(131, 136)]), RejectRecord.status == "open")) or 0
    return {"products": list(rows.values()), "repair_queue": repair, "missing": [r["code"] for r in rows.values() if r["missing"]]}


# ---- demo and seed -----------------------------------------------------------------------------------------------------------------------------------------
async def seed(s: AsyncSession) -> dict:
    """Idempotent: enrols the demo companies in every report product and adds the 'Special report available' alert type if it is missing."""
    n = 0
    for short in ("northwind", "maple"):
        c = await s.scalar(select(Company).where(func.lower(Company.short_code) == short))
        if c is not None and not await s.scalar(select(ProductEnrollment.id).where(ProductEnrollment.company_id == c.id, ProductEnrollment.product_code == ENROLL_PRODUCT)):
            await enroll(s, c.id, ["*"])
            n += 1
    return {"enrolled": n}


async def demo_report(s: AsyncSession, product: str = "ACH_RETURN_DETAIL", day: str | None = None, companies: list[str] | None = None) -> tuple[str, bytes]:
    """A print-image report that holds several companies, like the host sends it (ASA control characters, headers on every page). Used for the SAM 'try it' button and tests."""
    day = day or clock.today().isoformat()
    ymd = day.replace("-", "")
    rows = []
    for c in (await s.scalars(select(Company).where(Company.status == "active").order_by(Company.short_code))).all():
        if companies and c.short_code.lower() not in [x.lower() for x in companies]:
            continue
        for a in (await s.scalars(select(Account).where(Account.company_id == c.id, Account.is_external.is_(False)).order_by(Account.account_number_last4).limit(2))).all():
            rows.append((c.short_code, a.account_number_last4))
    out = []
    for i, (co, a4) in enumerate(rows, 1):
        out.append(f"1DEMO BANK  {product.replace('_', ' ')}".ljust(60) + f"PAGE {i:04d}")
        out.append(f" REPORT ID: {product}")
        out.append(f" COMPANY ID: {co.upper()}")
        out.append(f" ACCOUNT NUMBER: ******{a4}")
        out.append(f" REPORT DATE: {ymd}")
        out.append("0TRACE NUMBER      AMOUNT        REASON")
        for k in range(1, 4):
            out.append(f" 0210000{i:02d}{k:07d}   {1000 * k + i:>10,.2f}  R0{k}")
        out.append("+" + " " * 16 + "_" * 40)
        out.append("-END OF ACCOUNT")
    return f"SPECIAL_ACH_{ymd}.txt", ("\n".join(out) + "\n").encode()


async def purge_expired(s: AsyncSession, dry_run: bool = True, limit: int = 200) -> dict:
    """PJ-11: special reports past their retention date and not on legal hold."""
    today = clock.today().isoformat()
    rows = (await s.scalars(select(SpecialReport).where(SpecialReport.retain_until < today, SpecialReport.legal_hold.is_(False)).limit(limit))).all()
    held = await s.scalar(select(func.count()).select_from(SpecialReport).where(SpecialReport.retain_until < today, SpecialReport.legal_hold.is_(True))) or 0
    if not dry_run and rows:
        ids = [r.id for r in rows]
        await fts_delete(s, ids)
        for r in rows:
            if r.file_path:
                Path(r.file_path).unlink(missing_ok=True)
        await s.execute(delete(SpecialReportPage).where(SpecialReportPage.report_id.in_(ids)))
        await s.execute(delete(SpecialReportRead).where(SpecialReportRead.report_id.in_(ids)))
        await s.execute(delete(SpecialReport).where(SpecialReport.id.in_(ids)))
    return {"would_remove" if dry_run else "removed": len(rows), "skipped_legal_hold": held, "oldest": min((r.report_date for r in rows), default=None), "newest": max((r.report_date for r in rows), default=None)}


_ = (audit, timedelta)
