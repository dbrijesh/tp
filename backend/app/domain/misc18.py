"""Image archive (NOTE-05), client File Services (NOTE-06), bank lookup (NOTE-31) and payment hub sync status (NOTE-34).
Everything outside the app is simulated: the Titan image archive renders the same synthetic check picture the exception screen uses."""
from __future__ import annotations

import io
import zipfile
from datetime import timedelta
from decimal import Decimal

from fastapi import APIRouter, Depends, Query
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import security
from app.core.audit import audit
from app.core.clock import clock
from app.core.db import get_db, get_db_write
from app.core.deps import Ctx, get_scoped, require
from app.core.errors import AppError
from app.core.http import to_dict
from app.core.types import uuid7
from app.models.accounts import Account
from app.models.fileops import FileInstance
from app.models.identity import LegalEntity
from app.models.ops import PresentedItem
from app.models.payments import ApprovedBank, BankDirectory, Payee, PayeeAccount
from app.simulators.images import check_png

router = APIRouter(tags=["images-files-banks"])
RETENTION_DAYS = 7 * 365
MAX_ZIP = 500
SHARE_MINUTES = (15, 60, 24 * 60)


# ---- Titan image archive (NOTE-05) ----------------------------------------------------------------------------------------------------
class ImageArchivePort:
    """Port with one simulator behind it. A real Titan client would replace `render`."""
    def render(self, item: PresentedItem, acct: Account, payer: str, side: str) -> bytes:
        return check_png(side, item.check_number, format(item.amount, "f"), item.payee_name_ocr or "", payer, item.presented_date, acct.routing_number or "021000021",
                         acct.account_number_last4.zfill(10), "", "check")


ARCHIVE = ImageArchivePort()


def _item_dict(i: PresentedItem) -> dict:
    return {"id": i.id, "account_id": i.account_id, "check_number": i.check_number, "amount": format(i.amount, "f"), "presented_date": i.presented_date, "payee": i.payee_name_ocr,
            "channel": i.channel, "kind": "paid"}


async def _load_item(db: AsyncSession, ctx: Ctx, iid: str) -> tuple[PresentedItem, Account, str]:
    i = await get_scoped(db, ctx, PresentedItem, iid)
    ctx.need("pospay.view", i.account_id)
    a = await db.get(Account, i.account_id)
    le = await db.get(LegalEntity, a.legal_entity_id)
    return i, a, le.name if le else ""


@router.get("/images/search")
async def search_images(kind: str = Query("paid", pattern="^(paid|deposited|returned|lockbox)$"), account_id: str | None = None, check_number: str | None = None, amount_min: str | None = None,
                        amount_max: str | None = None, date_from: str | None = None, date_to: str | None = None, payee: str | None = None, limit: int = Query(100, le=500),
                        ctx: Ctx = Depends(require("pospay.view")), db: AsyncSession = Depends(get_db, scope="function")):
    """Seven years of images. Only paid checks exist in the simulator; the other kinds answer with an empty list rather than an error."""
    floor = (clock.today() - timedelta(days=RETENTION_DAYS)).isoformat()
    if date_from and date_from < floor:
        raise AppError("VALIDATION_ERROR", "Images are kept for 7 years. Choose a later start date.")
    if kind != "paid":
        return {"items": [], "total": 0, "note": f"No {kind} item images are loaded in this demo."}
    q = select(PresentedItem).where(PresentedItem.company_id.in_(ctx.company_ids), PresentedItem.presented_date >= (date_from or floor))
    for cond, v in ((PresentedItem.account_id == account_id, account_id), (PresentedItem.check_number == check_number, check_number)):
        if v:
            q = q.where(cond)
    if amount_min:
        q = q.where(PresentedItem.amount >= Decimal(amount_min))
    if amount_max:
        q = q.where(PresentedItem.amount <= Decimal(amount_max))
    if date_to:
        q = q.where(PresentedItem.presented_date <= date_to)
    if payee:
        q = q.where(PresentedItem.payee_name_ocr.ilike(f"%{payee}%"))
    rows = (await db.scalars(q.order_by(PresentedItem.presented_date.desc()).limit(limit))).all()
    return {"items": [_item_dict(r) for r in rows], "total": len(rows)}


@router.get("/images/{iid}/view")
async def view_image(iid: str, side: str = Query("front", pattern="^(front|back)$"), ctx: Ctx = Depends(require("pospay.view")), db: AsyncSession = Depends(get_db_write)):
    """Every view is audited, so this GET uses the writing session on purpose."""
    i, a, payer = await _load_item(db, ctx, iid)
    await audit(db, ctx, "image.viewed", "presented_item", i.id, after={"side": side, "check": i.check_number}, company_id=i.company_id)
    return Response(ARCHIVE.render(i, a, payer, side), media_type="image/png", headers={"Cache-Control": "private, no-store"})


@router.get("/images/{iid}/pdf")
async def image_pdf(iid: str, ctx: Ctx = Depends(require("pospay.view")), db: AsyncSession = Depends(get_db_write)):
    """One page per side, built without a PDF library: a small valid PDF that embeds nothing but the check facts and a note, since the picture is synthetic."""
    i, a, payer = await _load_item(db, ctx, iid)
    await audit(db, ctx, "image.downloaded", "presented_item", i.id, after={"format": "pdf"}, company_id=i.company_id)
    text = f"Check {i.check_number}  USD {i.amount:,.2f}  presented {i.presented_date}  account ****{a.account_number_last4}".replace("(", "[").replace(")", "]")
    stream = f"BT /F1 12 Tf 50 750 Td ({text}) Tj ET"
    objs = ["<< /Type /Catalog /Pages 2 0 R >>", "<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
            f"<< /Length {len(stream)} >>\nstream\n{stream}\nendstream", "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    out, offs = "%PDF-1.4\n", []
    for n, o in enumerate(objs, start=1):
        offs.append(len(out))
        out += f"{n} 0 obj\n{o}\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n" + "".join(f"{o:010d} 00000 n \n" for o in offs) + f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n"
    return Response(out.encode("latin-1", "replace"), media_type="application/pdf", headers={"Content-Disposition": f'attachment; filename="check-{i.check_number}.pdf"'})


class ZipIn(BaseModel):
    item_ids: list[str] = Field(min_length=1, max_length=MAX_ZIP)


@router.post("/images/zip")
async def images_zip(body: ZipIn, ctx: Ctx = Depends(require("pospay.view")), db: AsyncSession = Depends(get_db, scope="function")):
    """Bulk download, front and back for up to 500 items."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for iid in body.item_ids:
            i, a, payer = await _load_item(db, ctx, iid)
            for side in ("front", "back"):
                z.writestr(f"{i.account_id[-6:]}-{i.check_number}-{side}.png", ARCHIVE.render(i, a, payer, side))
    await audit(db, ctx, "image.bulk_downloaded", "presented_item", None, after={"count": len(body.item_ids)})
    return Response(buf.getvalue(), media_type="application/zip", headers={"Content-Disposition": 'attachment; filename="check-images.zip"'})


class ShareIn(BaseModel):
    minutes: int = 60


@router.post("/images/{iid}/share")
async def share_image(iid: str, body: ShareIn, ctx: Ctx = Depends(require("pospay.view")), db: AsyncSession = Depends(get_db, scope="function")):
    """A signed, time-limited link. Anyone holding it can see the front image until it expires, so the choices are short."""
    if body.minutes not in SHARE_MINUTES:
        raise AppError("VALIDATION_ERROR", "Choose 15 minutes, 1 hour or 24 hours.")
    i, _a, _p = await _load_item(db, ctx, iid)
    token = security.make_jwt({"img": i.id, "kind": "image_share"}, ttl=timedelta(minutes=body.minutes))
    await audit(db, ctx, "image.shared", "presented_item", i.id, after={"minutes": body.minutes}, company_id=i.company_id)
    return {"url": f"/open/shared-images/{token}", "expires_in_minutes": body.minutes}


@router.get("/open/shared-images/{token}")
async def shared_image(token: str, db: AsyncSession = Depends(get_db_write)):
    """Public by design: the signed token is the access. Each use is audited against the item's company."""
    claims = security.decode_jwt(token)
    if claims.get("kind") != "image_share":
        raise AppError("FORBIDDEN", "This link is not valid.")
    i = await db.get(PresentedItem, claims["img"])
    if i is None:
        raise AppError("NOT_FOUND", "The image is no longer available.")
    a = await db.get(Account, i.account_id)
    le = await db.get(LegalEntity, a.legal_entity_id)
    await audit(db, None, "image.share_opened", "presented_item", i.id, after={}, company_id=i.company_id)
    return Response(ARCHIVE.render(i, a, le.name if le else "", "front"), media_type="image/png", headers={"Cache-Control": "private, no-store"})


# ---- client File Services (NOTE-06) ---------------------------------------------------------------------------------------------------
@router.get("/file-services/files")
async def client_files(direction: str | None = Query(None, pattern="^(in|out)$"), status: str | None = None, interface: str | None = None, limit: int = Query(100, le=500),
                       ctx: Ctx = Depends(require("payments.view")), db: AsyncSession = Depends(get_db, scope="function")):
    """Files sent and received for this company through host-to-host. Bank-wide feeds (no company) are never shown here."""
    q = select(FileInstance).where(FileInstance.company_id.in_(ctx.company_ids))
    if direction:
        q = q.where(FileInstance.direction == direction)
    if status:
        q = q.where(FileInstance.status == status)
    if interface:
        q = q.where(FileInstance.interface_code == interface)
    rows = (await db.scalars(q.order_by(FileInstance.received_at.desc()).limit(limit))).all()
    return {"items": [to_dict(r, exclude={"path", "archive_path"}) for r in rows]}


@router.get("/file-services/files/{fid}/download")
async def client_file_download(fid: str, ctx: Ctx = Depends(require("payments.view")), db: AsyncSession = Depends(get_db_write)):
    """Only files the bank produced for the client (direction out) can be downloaded."""
    from pathlib import Path
    f = await get_scoped(db, ctx, FileInstance, fid)
    if f.direction != "out" or not (f.archive_path or f.path) or not Path(f.archive_path or f.path).is_file():
        raise AppError("NOT_FOUND", "This file is not available to download.")
    await audit(db, ctx, "fileservices.downloaded", "file_instance", f.id, after={"name": f.name}, company_id=f.company_id)
    return Response(Path(f.archive_path or f.path).read_bytes(), media_type="application/octet-stream", headers={"Content-Disposition": f'attachment; filename="{f.name}"'})


# ---- bank lookup (NOTE-31) ------------------------------------------------------------------------------------------------------------
@router.get("/bank-lookup/preferred")
async def preferred_banks(ctx: Ctx = Depends(require("payees.view")), db: AsyncSession = Depends(get_db, scope="function")):
    rows = (await db.scalars(select(ApprovedBank).where(ApprovedBank.company_id.in_(ctx.company_ids), ApprovedBank.status == "active").order_by(ApprovedBank.bank_name))).all()
    return {"items": [{"identifier": r.bank_identifier, "type": r.identifier_type, "name": r.bank_name} for r in rows]}


@router.get("/bank-lookup/search")
async def search_banks(q: str = Query("", max_length=60), directory: str = Query("any", pattern="^(any|fedach|fedwire|swift)$"), country: str | None = None, city: str | None = None,
                       limit: int = Query(25, le=100), ctx: Ctx = Depends(require("payees.view")), db: AsyncSession = Depends(get_db, scope="function")):
    """FedACH and Fedwire entries are ABA rows; SWIFT entries are BIC rows. Each result says which rails the bank supports and whether the company has approved it."""
    if len(q.strip()) < 2 and not city and not country:
        raise AppError("VALIDATION_ERROR", "Type at least 2 characters, or give a city or country.")
    st = select(BankDirectory)
    if directory in ("fedach", "fedwire"):
        st = st.where(BankDirectory.type == "aba", (BankDirectory.ach_participant if directory == "fedach" else BankDirectory.wire_participant).is_(True))
    elif directory == "swift":
        st = st.where(BankDirectory.type == "bic")
    if q.strip():
        st = st.where(or_(BankDirectory.identifier.ilike(f"{q.strip()}%"), BankDirectory.name.ilike(f"%{q.strip()}%")))
    if city:
        st = st.where(BankDirectory.city.ilike(f"%{city}%"))
    if country:
        st = st.where(BankDirectory.country == country.upper())
    rows = (await db.scalars(st.order_by(BankDirectory.name).limit(limit))).all()
    approved = {r.bank_identifier for r in (await db.scalars(select(ApprovedBank).where(ApprovedBank.company_id.in_(ctx.company_ids), ApprovedBank.status == "active"))).all()}
    return {"items": [{"identifier": r.identifier, "type": r.type, "name": r.name, "city": r.city, "country": r.country, "approved": r.identifier in approved,
                       "rails": [x for x, on in (("ACH", r.ach_participant), ("Wire", r.wire_participant), ("RTP", r.rtp_participant), ("FedNow", r.fednow_participant)) if on]} for r in rows]}


class PreferredIn(BaseModel):
    identifier: str


@router.post("/bank-lookup/preferred")
async def add_preferred(body: PreferredIn, ctx: Ctx = Depends(require("payees.edit")), db: AsyncSession = Depends(get_db, scope="function")):
    """Admins curate the list. A bank not yet approved starts as pending and goes through the normal approved-bank review."""
    d = await db.scalar(select(BankDirectory).where(BankDirectory.identifier == body.identifier))
    if d is None:
        raise AppError("NOT_FOUND", "That bank is not in the directory.")
    ex = await db.scalar(select(ApprovedBank).where(ApprovedBank.company_id == ctx.company_id, ApprovedBank.bank_identifier == d.identifier))
    if ex is None:
        ex = ApprovedBank(id=uuid7(), company_id=ctx.company_id, bank_identifier=d.identifier, identifier_type=d.type, bank_name=d.name, status="pending", created_by=ctx.user_id)
        db.add(ex)
    await audit(db, ctx, "bank.preferred_added", "approved_bank", ex.id, after={"identifier": d.identifier})
    return {"identifier": ex.bank_identifier, "status": ex.status}


# ---- payment hub sync status (NOTE-34) ------------------------------------------------------------------------------------------------
@router.get("/payee-accounts/hub-sync")
async def hub_sync(status: str | None = None, limit: int = Query(200, le=1000), ctx: Ctx = Depends(require("payees.view")), db: AsyncSession = Depends(get_db, scope="function")):
    """ACH accounts sync to PEP+ (FI-049) and wire accounts to PayPlus (FI-061). The status is kept on the account."""
    q = select(PayeeAccount, Payee).join(Payee, Payee.id == PayeeAccount.payee_id).where(PayeeAccount.company_id.in_(ctx.company_ids))
    if status:
        q = q.where(PayeeAccount.hub_sync_status == status)
    rows = (await db.execute(q.limit(limit))).all()
    out = []
    for pa, p in rows:
        rails = pa.rail_set or []
        hubs = [h for h, on in (("PEP+ (FI-049)", any(r.startswith("ach") for r in rails)), ("PayPlus (FI-061)", any(r.startswith("wire") for r in rails))) if on]
        out.append({"account_id": pa.id, "recipient": p.name, "code": p.code, "hubs": hubs, "status": pa.hub_sync_status if hubs else "Not required"})
    return {"items": out}
