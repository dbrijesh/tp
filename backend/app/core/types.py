"""Portable SQLAlchemy types (SPEC 4.4): Money (integer minor units), UTCDateTime (ISO text), UUID text."""
from __future__ import annotations

import time
import uuid
from datetime import UTC, datetime
from decimal import ROUND_HALF_EVEN, Decimal

from sqlalchemy import BigInteger, String, TypeDecorator

MONEY_SCALE = 4  # 4-decimal precision stored as integer
_FACTOR = Decimal(10) ** MONEY_SCALE


def to_minor(value: Decimal | str | int | None) -> int | None:
    if value is None:
        return None
    d = value if isinstance(value, Decimal) else Decimal(str(value))
    return int((d * _FACTOR).quantize(Decimal(1), rounding=ROUND_HALF_EVEN))


def from_minor(value: int | None) -> Decimal | None:
    if value is None:
        return None
    return Decimal(value) / _FACTOR


class Money(TypeDecorator):
    """Decimal <-> BIGINT minor units (x10^4). Never float."""

    impl = BigInteger
    cache_ok = True

    def process_bind_param(self, value, dialect):  # noqa: ANN001
        return to_minor(value)

    def process_result_value(self, value, dialect):  # noqa: ANN001
        return from_minor(value)


class UTCDateTime(TypeDecorator):
    """aware datetime <-> ISO-8601 UTC text (sortable, indexable)."""

    impl = String(32)
    cache_ok = True

    def process_bind_param(self, value, dialect):  # noqa: ANN001
        if value is None:
            return None
        if isinstance(value, str):
            return value
        if value.tzinfo is None:
            value = value.replace(tzinfo=UTC)
        return value.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"

    def process_result_value(self, value, dialect):  # noqa: ANN001
        if value is None:
            return None
        return datetime.fromisoformat(value.replace("Z", "+00:00"))


class GUID(TypeDecorator):
    """UUID stored as 36-char text everywhere (decision: text, not BLOB, for debuggability)."""

    impl = String(36)
    cache_ok = True

    def process_bind_param(self, value, dialect):  # noqa: ANN001
        return None if value is None else str(value)

    def process_result_value(self, value, dialect):  # noqa: ANN001
        return value


def uuid7() -> str:
    """Time-ordered UUID (RFC 9562 v7)."""
    ms = int(time.time() * 1000)
    rand = int.from_bytes(uuid.uuid4().bytes, "big")
    value = (ms & ((1 << 48) - 1)) << 80
    value |= 0x7 << 76
    value |= ((rand >> 64) & 0xFFF) << 64
    value |= 0b10 << 62
    value |= rand & ((1 << 62) - 1)
    return str(uuid.UUID(int=value))


def utcnow() -> datetime:
    return datetime.now(UTC)
