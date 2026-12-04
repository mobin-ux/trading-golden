"""Tehran gold-market session clock."""

from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

WEEKDAY = {
    "mon": 0,
    "tue": 1,
    "wed": 2,
    "thu": 3,
    "fri": 4,
    "sat": 5,
    "sun": 6,
}


def _minutes(hhmm: str) -> int:
    hour, minute = hhmm.split(":")
    return int(hour) * 60 + int(minute)


def in_tehran_session(
    ts: datetime,
    *,
    timezone: str = "Asia/Tehran",
    open_hm: str = "11:00",
    close_hm: str = "18:00",
    weekdays: tuple[str, ...] = ("sat", "sun", "mon", "tue", "wed"),
) -> bool:
    local = ts.astimezone(ZoneInfo(timezone))
    allowed = {WEEKDAY[day] for day in weekdays}
    if local.weekday() not in allowed:
        return False
    minute = local.hour * 60 + local.minute
    return _minutes(open_hm) <= minute < _minutes(close_hm)
