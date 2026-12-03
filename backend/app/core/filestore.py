"""FileStore interface with a local-folder implementation (SPEC 4.2): statements, images, exports, uploads, outbound messages."""
from __future__ import annotations

import re
from pathlib import Path
from typing import Protocol

from app.core.config import settings


class FileStore(Protocol):
    def put(self, key: str, data: bytes) -> str: ...
    def get(self, key: str) -> bytes: ...
    def exists(self, key: str) -> bool: ...
    def delete(self, key: str) -> None: ...


class LocalFileStore:
    def __init__(self, root: Path | None = None) -> None:
        self.root = root or (settings.data_dir / "files")
        self.root.mkdir(parents=True, exist_ok=True)

    def _path(self, key: str) -> Path:
        safe = re.sub(r"[^A-Za-z0-9_./\-]", "_", key).lstrip("/")
        p = (self.root / safe).resolve()
        if self.root.resolve() not in p.parents and p != self.root.resolve():
            raise ValueError("invalid key")
        return p

    def put(self, key: str, data: bytes) -> str:
        p = self._path(key)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)
        return key

    def get(self, key: str) -> bytes:
        return self._path(key).read_bytes()

    def exists(self, key: str) -> bool:
        return self._path(key).exists()

    def delete(self, key: str) -> None:
        self._path(key).unlink(missing_ok=True)


store: FileStore = LocalFileStore()
