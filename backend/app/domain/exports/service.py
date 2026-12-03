"""Export centre (RPT-06, RPT-07, TXN-01): large exports run as tracked background jobs, streamed to files, downloadable for 7 days.
Data sources and file formats are registries so each module/format plugs in without touching the job runner."""
from __future__ import annotations

import csv
import json
import logging
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass, field
from datetime import timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import registries as R
from app.core.clock import clock
from app.core.config import settings
from app.core.db import read_session, write_session
from app.core.deps import Ctx, build_ctx
from app.core.errors import AppError
from app.core.types import utcnow
from app.models.platform import ExportJob

log = logging.getLogger("etreasury.export")
EXPORT_DIR = settings.data_dir / "files" / "exports"


@dataclass
class Col:
    key: str
    label: str
    align: str = "left"
    kind: str = "text"  # text|money|int|date


@dataclass
class Dataset:
    title: str
    columns: list[Col]
    rows: AsyncIterator[dict]
    group_key: str | None = None
    sum_cols: list[str] = field(default_factory=list)
    meta: dict = field(default_factory=dict)
    account_order: bool = False  # BAI2/MT/camt writers need rows ordered by account then date


SourceFn = Callable[[AsyncSession, Ctx, dict, dict], Awaitable[Dataset]]
SOURCES: dict[str, tuple[str, SourceFn]] = {}  # name -> (required permission, builder)
WRITERS: dict[str, tuple[str, str, Callable[..., Awaitable[int]]]] = {}  # fmt -> (extension, content-type, writer)


def register_source(name: str, perm: str, fn: SourceFn) -> None:
    SOURCES[name] = (perm, fn)


def register_writer(fmt: str, ext: str, ctype: str, fn: Callable[..., Awaitable[int]]) -> None:
    WRITERS[fmt] = (ext, ctype, fn)


# ---- transactions source ---------------------------------------------------------------------------------------
TXN_DEFAULT_COLS = ["posted_date", "value_date", "account", "status", "dc", "amount", "currency", "bai_type_code", "rail", "description", "counterparty_name", "bank_ref",
                    "customer_ref", "check_number"]
MONEY_KEYS = {"amount", "base_amount", "running_ledger", "running_available", "signed_amount"}


async def txn_source(s: AsyncSession, ctx: Ctx, filters: dict, options: dict) -> Dataset:
    from app.domain.transactions import service as tsvc

    labels = {k: (l, a) for k, l, a, _d, _g in R.TXN_COLUMNS}
    keys = options.get("columns") or TXN_DEFAULT_COLS
    if options.get("include_bai"):
        keys = list(dict.fromkeys([*keys, "bai_type_code", "bai_description"]))
    if options.get("include_addenda"):
        keys = list(dict.fromkeys([*keys, "addenda_type", "addenda_text", "remittance_text"]))
    cols = [Col(k, labels.get(k, (k, "left"))[0], labels.get(k, (k, "left"))[1], "money" if k in MONEY_KEYS else "text") for k in keys if k not in ("image", "tags")]
    cols = [c for c in cols if c.key != "tags"]
    gb = options.get("group_by")
    gcol = {"date": "posted_date", "account": "account_id", "bai": "bai_type_code", "counterparty": "counterparty_name", "rail": "rail", "bai_group": "bai_group", "status": "status"}.get(gb)
    sort = [{"col": gcol, "dir": "asc"}, {"col": "posted_date", "dir": "asc"}] if gcol else [{"col": "account_id", "dir": "asc"}, {"col": "posted_date", "dir": "asc"}]

    async def rows() -> AsyncIterator[dict]:
        cursor = None
        while True:
            async with read_session() as rs:
                page = await tsvc.search(rs, ctx, {"filters": filters, "sort": sort, "limit": 500, "cursor": cursor})
            for it in page["items"]:
                yield it
            cursor = page["next_cursor"]
            if not cursor:
                break

    return Dataset("Transactions", cols, rows(), group_key={"account_id": "account"}.get(gcol, gcol) if gcol else None, sum_cols=["amount"] if any(c.key == "amount" for c in cols) else [],
                   meta={"filters": filters}, account_order=not gcol)


async def accounts_source(s: AsyncSession, ctx: Ctx, filters: dict, options: dict) -> Dataset:
    from app.domain.accounts import service as asvc

    res = await asvc.search(s, ctx, {"filters": filters, "limit": 2000, "balance_columns": options.get("balance_columns") or R.DEFAULT_BALANCE_COLUMNS})
    bal_keys = options.get("balance_columns") or R.DEFAULT_BALANCE_COLUMNS
    labels = {k: l for k, l, *_ in R.BALANCE_TYPES}
    cols = [Col("nickname", "Account"), Col("number_masked", "Number"), Col("legal_entity", "Legal entity"), Col("bank_name", "Bank"), Col("subtype_label", "Type"), Col("currency", "Ccy"),
            Col("status", "Status"), *[Col(f"bal_{k}", labels[k], "right", "money") for k in bal_keys], Col("base_current_ledger", "Ledger (base USD)", "right", "money")]

    async def rows() -> AsyncIterator[dict]:
        for it in res["items"]:
            yield {**it, **{f"bal_{k}": (it.get("balances") or {}).get(k) for k in bal_keys}}

    return Dataset("Accounts and balances", cols, rows(), sum_cols=["base_current_ledger"], meta={"filters": filters})


register_source("transactions", "transactions.export", txn_source)
register_source("accounts", "accounts.export", accounts_source)


# ---- writers ------------------------------------------------------------------------------------------------------------
def _cell(v: Any, kind: str) -> Any:
    if v is None:
        return ""
    if kind == "money":
        try:
            return float(Decimal(str(v)))
        except Exception:  # noqa: BLE001
            return v
    return v


async def _grouped(ds: Dataset) -> AsyncIterator[tuple[str, dict | None, dict]]:
    """Yields ('row', row, {}) and ('subtotal', None, {key,count,sums}) at group changes, then ('total', ...)."""
    cur_key: Any = object()
    cnt, sums, gcount, gsums = 0, {c: Decimal(0) for c in ds.sum_cols}, 0, {c: Decimal(0) for c in ds.sum_cols}
    async for r in ds.rows:
        if ds.group_key:
            k = r.get(ds.group_key)
            if cur_key is not None and k != cur_key and cnt:
                yield "subtotal", None, {"key": cur_key, "count": gcount, "sums": dict(gsums)}
                gcount, gsums = 0, {c: Decimal(0) for c in ds.sum_cols}
            cur_key = k
        yield "row", r, {}
        cnt += 1
        gcount += 1
        for c in ds.sum_cols:
            try:
                v = Decimal(str(r.get(c) or 0))
                if "dc" in r and r["dc"] == "D" and c == "amount":
                    v = -v
                sums[c] += v
                gsums[c] += v
            except Exception:  # noqa: BLE001
                pass
    if ds.group_key and gcount:
        yield "subtotal", None, {"key": cur_key, "count": gcount, "sums": dict(gsums)}
    yield "total", None, {"count": cnt, "sums": sums}


async def write_csv(path: Path, ds: Dataset, options: dict, progress: Callable[[int], Awaitable[None]], total_hint: int | None = None) -> int:
    n = 0
    with path.open("w", newline="", encoding="utf-8-sig") as fh:
        w = csv.writer(fh)
        w.writerow([c.label for c in ds.columns])
        async for kind, r, info in _grouped(ds):
            if kind == "row":
                w.writerow([("" if r.get(c.key) is None else r.get(c.key)) for c in ds.columns])
                n += 1
                if n % 5000 == 0:
                    await progress(min(95, 5 + n // 2000))
            elif kind == "subtotal" and options.get("subtotals"):
                w.writerow([f"Subtotal {info['key']} ({info['count']} items)"] + [""] * (len(ds.columns) - 1 - len(ds.sum_cols)) + [format(info["sums"].get(c, ""), "f") for c in ds.sum_cols])
            elif kind == "total":
                w.writerow([f"Total ({info['count']} items; debits negative)"] + [""] * (len(ds.columns) - 1 - len(ds.sum_cols)) + [format(info["sums"].get(c, ""), "f") for c in ds.sum_cols])
    return n


async def write_xlsx(path: Path, ds: Dataset, options: dict, progress: Callable[[int], Awaitable[None]], total_hint: int | None = None) -> int:
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill

    wb = Workbook(write_only=True)
    ws = wb.create_sheet(ds.title[:30])
    head_font = Font(bold=True, color="FFFFFF")
    head_fill = PatternFill("solid", fgColor="378A2E")
    from openpyxl.cell import WriteOnlyCell

    hdr = []
    for c in ds.columns:
        cell = WriteOnlyCell(ws, value=c.label)
        cell.font, cell.fill = head_font, head_fill
        cell.alignment = Alignment(horizontal="right" if c.align == "right" else "left")
        hdr.append(cell)
    ws.append(hdr)
    n = 0
    bold = Font(bold=True)

    def money_cells(vals: list[Any]) -> list:
        out = []
        for c, v in zip(ds.columns, vals, strict=False):
            cell = WriteOnlyCell(ws, value=_cell(v, c.kind))
            if c.kind == "money" and v not in ("", None):
                cell.number_format = "#,##0.00;[Red]-#,##0.00"
            out.append(cell)
        return out

    async for kind, r, info in _grouped(ds):
        if kind == "row":
            ws.append(money_cells([r.get(c.key) for c in ds.columns]))
            n += 1
            if n % 5000 == 0:
                await progress(min(95, 5 + n // 2000))
        elif kind in ("subtotal", "total") and (kind == "total" or options.get("subtotals")):
            vals: list[Any] = [""] * len(ds.columns)
            vals[0] = f"{'Subtotal ' + str(info['key']) if kind == 'subtotal' else 'Total'} ({info['count']} items; debits negative)"
            for c in ds.sum_cols:
                idx = next((i for i, col in enumerate(ds.columns) if col.key == c), None)
                if idx is not None:
                    vals[idx] = format(info["sums"][c], "f")
            cells = money_cells(vals)
            for cell in cells:
                cell.font = bold
            ws.append(cells)
    wb.save(path)
    return n


async def write_json(path: Path, ds: Dataset, options: dict, progress: Callable[[int], Awaitable[None]], total_hint: int | None = None) -> int:
    n = 0
    with path.open("w", encoding="utf-8") as fh:
        fh.write('{"title": %s, "generated_at": %s, "items": [' % (json.dumps(ds.title), json.dumps(clock.now().isoformat())))
        first = True
        async for r in ds.rows:
            fh.write(("" if first else ",") + json.dumps({c.key: r.get(c.key) for c in ds.columns}, default=str))
            first = False
            n += 1
            if n % 5000 == 0:
                await progress(min(95, 5 + n // 2000))
        fh.write("]}")
    return n


async def write_pdf(path: Path, ds: Dataset, options: dict, progress: Callable[[int], Awaitable[None]], total_hint: int | None = None) -> int:
    from app.formats.pdf import Doc

    rows: list[list[Any]] = []
    n = 0
    async for r in ds.rows:
        rows.append([r.get(c.key) for c in ds.columns])
        n += 1
        if n > 5000:
            raise AppError("VALIDATION_ERROR", "PDF exports are limited to 5,000 rows. Use CSV or Excel for larger sets.")
    doc = Doc(ds.title, landscape=len(ds.columns) > 7, subtitle=f"Generated {clock.now():%Y-%m-%d %H:%M} UTC  |  {n} rows")
    doc.table([c.label for c in ds.columns], rows, aligns=["R" if c.align == "right" else "L" for c in ds.columns], size=7)
    path.write_bytes(doc.output_bytes())
    return n


register_writer("csv", "csv", "text/csv", write_csv)
register_writer("xlsx", "xlsx", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", write_xlsx)
register_writer("json", "json", "application/json", write_json)
register_writer("pdf", "pdf", "application/pdf", write_pdf)


# ---- job runner ------------------------------------------------------------------------------------------------------------
async def run_export(job_id: str) -> None:
    from app.domain.alerts import service as alerts

    async with read_session() as s:
        job = await s.get(ExportJob, job_id)
        ctx = await build_ctx(s, job.user_id, job.company_id)
        perm, builder = SOURCES[job.source]
        ext, _ctype, writer = WRITERS[job.format]
        filters, options, fmt = job.filters_json, job.options_json, job.format
    async with write_session() as s:
        j = await s.get(ExportJob, job_id)
        j.status, j.progress = "running", 3
    try:
        EXPORT_DIR.mkdir(parents=True, exist_ok=True)
        out_dir = EXPORT_DIR / job.company_id
        out_dir.mkdir(exist_ok=True)
        path = out_dir / f"{job_id}.{ext}"
        async with read_session() as s:
            ds = await builder(s, ctx, filters, options)

            async def progress(p: int) -> None:
                async with write_session() as ws_:
                    jj = await ws_.get(ExportJob, job_id)
                    jj.progress = p

            n = await writer(path, ds, options, progress)
        stamp = clock.now().strftime("%Y%m%d-%H%M")
        async with write_session() as s:
            j = await s.get(ExportJob, job_id)
            j.status, j.progress, j.row_count, j.file_key = "done", 100, n, str(path.relative_to(settings.data_dir))
            j.filename = f"{job.source}-{stamp}.{ext}"
            j.expires_at = utcnow() + timedelta(days=7)
            await alerts.emit(s, "report.ready", job.company_id, user_id=job.user_id, title=f"Export ready: {j.filename}", body=f"{n:,} rows. Available for 7 days.",
                              link=f"/exports?job={job_id}")
        from app.core.events import bus

        bus.publish("job.progress", {"company_id": job.company_id, "user_id": job.user_id, "job_id": job_id, "kind": "export", "progress": 100, "status": "done"})
    except Exception as e:  # noqa: BLE001
        log.exception("export %s failed", job_id)
        async with write_session() as s:
            j = await s.get(ExportJob, job_id)
            j.status, j.error = "failed", str(e)[:290]
        _ = fmt


async def cleanup_expired() -> int:
    n = 0
    async with write_session() as s:
        for j in (await s.scalars(select(ExportJob).where(ExportJob.expires_at < utcnow(), ExportJob.file_key.is_not(None)))).all():
            p = settings.data_dir / j.file_key
            p.unlink(missing_ok=True)
            j.file_key, j.status = None, "expired"
            n += 1
    return n
