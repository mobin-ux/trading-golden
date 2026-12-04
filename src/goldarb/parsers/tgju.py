"""Pure TGJU ajax.json parser."""

from __future__ import annotations

from datetime import datetime, timezone

from goldarb.models import RawQuote
from goldarb.numbers import parse_number, to_toman
from goldarb.parsers.timeutil import tgju_timestamp


def parse_tgju(payload: dict, symbol_map: dict, fetched_at: datetime | None = None) -> list[RawQuote]:
    fetched_at = fetched_at or datetime.now(timezone.utc)
    current = payload.get("current", payload)
    if not isinstance(current, dict):
        return []
    grouped: dict[str, dict] = {}
    for key, spec in symbol_map.items():
        row = current.get(key)
        if not isinstance(row, dict):
            continue
        price = parse_number(row.get("p"))
        if price is None:
            continue
        unit = spec["unit"]
        value = price if unit == "usd" else to_toman(price, unit)
        instrument = spec["instrument"]
        role = spec.get("role", "last")
        slot = grouped.setdefault(
            instrument,
            {
                "currency": "USD" if unit == "usd" else "TOMAN",
                "bid": None,
                "ask": None,
                "last": None,
                "ts": fetched_at,
            },
        )
        slot[role] = value
        slot["ts"] = tgju_timestamp(row.get("ts"), slot["ts"])
        if role != "last":
            # Live bid/ask stamps should win over the daily print.
            live = tgju_timestamp(row.get("ts"), fetched_at)
            if slot["ts"] is None or live >= slot["ts"]:
                slot["ts"] = live
    quotes: list[RawQuote] = []
    for instrument, slot in grouped.items():
        quotes.append(
            RawQuote(
                instrument=instrument,
                source="tgju",
                currency=slot["currency"],
                ts=slot["ts"],
                bid=slot["bid"],
                ask=slot["ask"],
                last=slot["last"],
            )
        )
    return quotes


def parse_tgju_history(payload: dict) -> list[dict]:
    """Daily rows: open, low, high, close, change, pct, gregorian, jalali. Prices are raw."""
    rows = []
    for item in payload.get("data", []):
        if not isinstance(item, list) or len(item) < 7:
            continue
        rows.append(
            {
                "open": parse_number(item[0]),
                "low": parse_number(item[1]),
                "high": parse_number(item[2]),
                "close": parse_number(item[3]),
                "date": str(item[6]),
                "jalali": str(item[7]) if len(item) > 7 else "",
            }
        )
    return rows
