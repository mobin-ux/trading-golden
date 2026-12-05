"""Gold-weight changes over a day, a week, a month, and a year.

The initial weight is the pure-gram value of the paper stake at the first price.
Later windows compare with the last daily mark on or before the cutoff. A book
that is younger than the window is measured from that initial weight instead.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo

TEHRAN = ZoneInfo("Asia/Tehran")

WINDOWS = (
    ("day", "روز", 1),
    ("week", "هفته", 7),
    ("month", "ماه", 30),
    ("year", "سال", 365),
)


def tehran_day(ts: datetime) -> str:
    if ts.tzinfo is None:
        ts = ts.replace(tzinfo=timezone.utc)
    return ts.astimezone(TEHRAN).date().isoformat()


def period_changes(
    marks: list[dict[str, Any]],
    latest: float | None,
    initial: float | None,
    now: datetime,
) -> list[dict[str, Any]]:
    ordered = sorted((row for row in marks if row.get("day") and row.get("gram_wealth") is not None), key=lambda row: str(row["day"]))
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    today = now.astimezone(TEHRAN).date()
    rows = []
    for key, label, days in WINDOWS:
        cutoff = (today - timedelta(days=days)).isoformat()
        prior = [row for row in ordered if str(row["day"]) <= cutoff]
        complete = bool(prior)
        start = float(prior[-1]["gram_wealth"]) if prior else initial
        delta = None if latest is None or start is None else latest - start
        pct = None if delta is None or start in (None, 0) else delta / start
        rows.append(
            {
                "key": key,
                "label": label,
                "days": days,
                "complete": complete,
                "start_gram": start,
                "end_gram": latest,
                "delta": delta,
                "pct": pct,
            }
        )
    return rows
