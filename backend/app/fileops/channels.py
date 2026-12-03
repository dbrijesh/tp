"""ChannelPort and its simulated implementations (FOPS-01..04). All simulated channels are folders under data/fileops/<partner>/{inbound,outbound,archive,error,ack}.
TIBCO additionally logs every message to the tibco_message table. Real adapters can replace these with no change to interfaces."""
from __future__ import annotations

import fnmatch
import hashlib
import json
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.clock import clock
from app.core.config import settings
from app.core.types import uuid7
from app.models.fileops import TibcoMessage

SUBDIRS = ("inbound", "outbound", "archive", "error", "ack")


def root() -> Path:
    return settings.data_dir / "fileops"


def partner_dir(partner: str, sub: str) -> Path:
    d = root() / partner.lower() / sub
    d.mkdir(parents=True, exist_ok=True)
    return d


@dataclass
class Pending:
    path: Path
    name: str
    size: int
    mtime: float


class ChannelPort(Protocol):
    code: str

    def list_inbound(self, partner: str, pattern: str | None = None, trigger_suffix: str | None = None, min_age_s: float = 0) -> list[Pending]: ...
    def read(self, p: Pending) -> bytes: ...
    def deliver(self, partner: str, name: str, data: bytes, destination: str | None = None) -> Path: ...
    def archive(self, p: Pending, run_id: str, ok: bool = True) -> Path: ...
    def health(self, partner: str) -> dict: ...


class LocalFolderChannel:
    code = "local"

    def list_inbound(self, partner: str, pattern: str | None = None, trigger_suffix: str | None = None, min_age_s: float = 0) -> list[Pending]:
        out = []
        now = clock.now().timestamp()
        for f in sorted(partner_dir(partner, "inbound").iterdir()):
            if not f.is_file() or f.suffix in (".done", ".ok", ".part"):
                continue
            if pattern and not fnmatch.fnmatch(f.name, pattern):
                continue
            if trigger_suffix and not f.with_name(f.name + trigger_suffix).exists():
                continue  # trigger file not there yet
            st = f.stat()
            if min_age_s and (now - st.st_mtime) < min_age_s and not settings.env == "test":
                continue  # size-stable check: file still being written
            out.append(Pending(f, f.name, st.st_size, st.st_mtime))
        return out

    def read(self, p: Pending) -> bytes:
        return p.path.read_bytes()

    def deliver(self, partner: str, name: str, data: bytes, destination: str | None = None) -> Path:
        path = partner_dir(partner, "outbound") / name
        path.write_bytes(data)
        return path

    def archive(self, p: Pending, run_id: str, ok: bool = True) -> Path:
        dest = partner_dir(p.path.parent.parent.name, "archive" if ok else "error") / f"{run_id[:8]}_{p.name}"
        shutil.move(str(p.path), dest)
        for sfx in (".done", ".ok"):
            t = p.path.with_name(p.path.name + sfx)
            if t.exists():
                t.unlink()
        return dest

    def health(self, partner: str) -> dict:
        inbound = [f for f in partner_dir(partner, "inbound").iterdir() if f.is_file()]
        return {"queue_depth": len(inbound), "folders": {s: str(partner_dir(partner, s)) for s in SUBDIRS}}


class SimulatedSftpChannel(LocalFolderChannel):
    code = "sftp"


class SimulatedMqChannel(LocalFolderChannel):
    code = "mq"


class HttpChannel(LocalFolderChannel):
    """Simulated HTTP API: payloads are posted to the outbound folder; no network call is made."""
    code = "http"


class SimulatedTibcoChannel(LocalFolderChannel):
    """Messages and files go to data/fileops/tibco/outbound/<destination>/ and are logged to tibco_message. An in-process subscriber can consume and ack."""
    code = "tibco"

    def deliver(self, partner: str, name: str, data: bytes, destination: str | None = None) -> Path:
        dest = destination or partner.lower()
        d = root() / "tibco" / "outbound" / dest
        d.mkdir(parents=True, exist_ok=True)
        path = d / name
        path.write_bytes(data)
        return path


CHANNELS: dict[str, ChannelPort] = {c.code: c for c in (LocalFolderChannel(), SimulatedSftpChannel(), SimulatedMqChannel(), HttpChannel(), SimulatedTibcoChannel())}  # type: ignore[misc]


def channel(code: str) -> ChannelPort:
    return CHANNELS.get(code, CHANNELS["local"])


async def log_tibco(s: AsyncSession, destination: str, data: bytes, interface_code: str | None, path: Path | None, headers: dict | None = None,
                    correlation_id: str | None = None, direction: str = "out") -> TibcoMessage:
    preview = data[:300].decode("utf-8", "replace").replace("\x00", "")
    m = TibcoMessage(id=uuid7(), destination=destination, direction=direction, correlation_id=correlation_id or uuid7()[:18],
                     headers_json={"interface": interface_code, "sha256": hashlib.sha256(data).hexdigest()[:16], "size": len(data), **(headers or {})},
                     payload_preview=preview, payload_path=str(path) if path else None, delivery_status="sent", interface_code=interface_code)
    s.add(m)
    return m


def tibco_consume(destination: str | None = None) -> list[dict]:
    """In-process subscriber: reads files waiting under tibco/outbound/<destination>, writes an ack JSON next to them and returns what it saw."""
    base = root() / "tibco" / "outbound"
    seen = []
    if not base.exists():
        return seen
    for d in base.iterdir():
        if destination and d.name != destination:
            continue
        for f in d.iterdir():
            if f.is_file() and f.suffix != ".ack":
                ack = f.with_name(f.name + ".ack")
                if not ack.exists():
                    ack.write_text(json.dumps({"consumed": True, "name": f.name, "at": clock.now().isoformat()}))
                    seen.append({"destination": d.name, "name": f.name})
    return seen
