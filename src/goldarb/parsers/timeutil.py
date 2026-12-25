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
    """Read a TGJU clock in the zone that lands nearest the fetch time.

    Domestic live clocks have arrived as Asia/Tehran wall time. The ounce print
    has also arrived as UTC. The nearer reading keeps a live ounce from looking
    hours old, and a Tehran clock still wins when that is the closer match.
    """
    if not text or not isinstance(text, str) or len(text.strip()) < 10:
        return fallback
    try:
        naive = datetime.strptime(text.strip(), "%Y-%m-%d %H:%M:%S")
    except ValueError:
        return fallback
    as_tehran = naive.replace(tzinfo=TEHRAN).astimezone(timezone.utc)
    as_utc = naive.replace(tzinfo=timezone.utc)
    tehran_gap = abs((as_tehran - fallback).total_seconds())
    utc_gap = abs((as_utc - fallback).total_seconds())
    chosen = as_utc if utc_gap < tehran_gap else as_tehran
    ahead = (chosen - fallback).total_seconds()
    if 0 < ahead <= 600:
        return fallback
    return chosen
