"""ClockPort: controllable clock so the simulator can advance time for demos and tests (SPEC 12)."""
from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

from app.core.config import settings


class ClockPort:
    def __init__(self) -> None:
        self._offset = timedelta(0)
        self._frozen: datetime | None = None

    def now(self) -> datetime:
        if self._frozen is not None:
            return self._frozen
        return datetime.now(UTC) + self._offset

    @property
    def tz(self) -> ZoneInfo:
        return ZoneInfo(settings.bank_tz)

    def bank_now(self) -> datetime:
        return self.now().astimezone(self.tz)

    def today(self) -> date:
        """Business date in bank time zone."""
        return self.bank_now().date()

    def advance(self, **kw: float) -> None:
        self._offset += timedelta(**kw)

    def freeze(self, at: datetime | None) -> None:
        self._frozen = at

    def reset(self) -> None:
        self._offset = timedelta(0)
        self._frozen = None


clock = ClockPort()
