"""Pure Navasan /latest parser.

The 2019 guide example is Toman-scale. Pass unit='rial' when a key is known to return Rial.
"""

from __future__ import annotations

from datetime import datetime, timezone

from goldarb.models import RawQuote
from goldarb.numbers import parse_number, to_toman
from goldarb.parsers.timeutil import epoch_seconds


def parse_navasan(
    payload: dict,
    symbol_map: dict,
    *,
    unit: str = "toman",
    fetched_at: datetime | None = None,
) -> list[RawQuote]:
    fetched_at = fetched_at or datetime.now(timezone.utc)
    quotes: list[RawQuote] = []
    for key, instrument in symbol_map.items():
        row = payload.get(key)
        if not isinstance(row, dict):
            continue
        price = parse_number(row.get("value"))
        if price is None:
            continue
        value = price if unit == "usd" else to_toman(price, unit)
        ts = fetched_at
        if row.get("timestamp"):
            ts = epoch_seconds(row["timestamp"])
        quotes.append(
            RawQuote(
                instrument=instrument,
                source="navasan",
                currency="TOMAN",
                ts=ts,
                last=value,
            )
        )
    return quotes
