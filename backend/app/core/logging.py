"""Structured JSON logging with trace_id and PII masking (SPEC 12)."""
from __future__ import annotations

import json
import logging
import re
import sys
from datetime import UTC, datetime

_MASK = [(re.compile(r"\b\d{9,17}\b"), "[acct]"), (re.compile(r"\b\d{3}-\d{2}-\d{4}\b"), "[ssn]"),
         (re.compile(r"(?i)(password|secret|token)=[^&\s]+"), r"\1=[redacted]")]


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        msg = record.getMessage()
        for rx, rep in _MASK:
            msg = rx.sub(rep, msg)
        out = {"ts": datetime.now(UTC).isoformat(timespec="milliseconds"), "level": record.levelname, "logger": record.name, "msg": msg}
        if record.exc_info:
            out["exc"] = self.formatException(record.exc_info)
        return json.dumps(out)


def setup_logging() -> None:
    root = logging.getLogger()
    if any(isinstance(h.formatter, JsonFormatter) for h in root.handlers):
        return
    h = logging.StreamHandler(sys.stdout)
    h.setFormatter(JsonFormatter())
    root.handlers = [h]
    root.setLevel(logging.INFO)
    logging.getLogger("uvicorn.access").disabled = True
    logging.getLogger("apscheduler").setLevel(logging.WARNING)
    logging.getLogger("sqlalchemy.engine").setLevel(logging.WARNING)
