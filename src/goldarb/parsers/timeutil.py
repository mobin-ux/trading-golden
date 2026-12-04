"""Timestamp helpers shared by parsers."""

from __future__ import annotations

from datetime import datetime, timezone
from zoneinfo import ZoneInfo

TEHRAN = ZoneInfo("Asia/Tehran")


def epoch_seconds(value: object, *, millis: bool = False) -> datetime:
    number = float(value)  # type: ignore[arg-type]
    if millis or number > 10_000_000_000:
        number = number / 1000.0
    return datetime.fromtimestamp(number, tz=timezone.utc)


def tgju_timestamp(text: object, fallback: datetime) -> datetime:
    """TGJU `ts` strings are Asia/Tehran wall time."""
    if not text or not isinstance(text, str) or len(text.strip()) < 10:
        return fallback
    try:
        naive = datetime.strptime(text.strip(), "%Y-%m-%d %H:%M:%S")
    except ValueError:
        return fallback
    return naive.replace(tzinfo=TEHRAN).astimezone(timezone.utc)
