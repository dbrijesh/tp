"""Simulated notification gateways: email / SMS / push / voice write to dev_outbox (email also as .eml). Webhooks POST for real."""
from __future__ import annotations

import re
from email.message import EmailMessage

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.types import utcnow, uuid7
from app.models.comms import DevOutbox


async def send(s: AsyncSession, channel: str, to: str, body: str, subject: str | None = None, user_id: str | None = None,
               company_id: str | None = None, alert_id: str | None = None) -> DevOutbox:
    row = DevOutbox(id=uuid7(), channel=channel, to_addr=to, subject=subject, body=body, at=utcnow(), user_id=user_id,
                    company_id=company_id, alert_id=alert_id)
    if channel == "email":
        msg = EmailMessage()
        msg["From"] = "no-reply@demobank.example"
        msg["To"] = to
        msg["Subject"] = subject or "(no subject)"
        msg.set_content(body)
        mail_dir = settings.data_dir / "mail"
        mail_dir.mkdir(exist_ok=True)
        name = f"{utcnow().strftime('%Y%m%dT%H%M%S')}_{re.sub(r'[^a-z0-9]+', '_', to.lower())[:40]}_{row.id[:8]}.eml"
        (mail_dir / name).write_bytes(bytes(msg))
        row.eml_file = name
    s.add(row)
    return row
