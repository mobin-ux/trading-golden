"""Pure BrsApi Gold_Currency parser. Prices are Toman unless `unit` says otherwise."""

from __future__ import annotations

from datetime import datetime, timezone

from goldarb.models import RawQuote
from goldarb.numbers import parse_number, to_toman
from goldarb.parsers.timeutil import epoch_seconds


def _unit_to_toman(price: float, unit: object) -> float:
    text = str(unit or "تومان")
    if "ریال" in text or text.lower() in {"irr", "rial"}:
        return to_toman(price, "rial")
    return float(price)


def parse_brsapi(payload: dict, symbol_map: dict, fetched_at: datetime | None = None) -> list[RawQuote]:
    fetched_at = fetched_at or datetime.now(timezone.utc)
    wanted = {key.upper(): instrument for key, instrument in symbol_map.items()}
    quotes: list[RawQuote] = []
    for section in ("gold", "currency"):
        for row in payload.get(section, []) or []:
            if not isinstance(row, dict):
                continue
            symbol = str(row.get("symbol") or "").upper()
            instrument = wanted.get(symbol)
            if instrument is None:
                continue
            price = parse_number(row.get("price"))
            if price is None:
                continue
            ts = fetched_at
            if row.get("time_unix"):
                ts = epoch_seconds(row["time_unix"])
            quotes.append(
                RawQuote(
                    instrument=instrument,
                    source="brsapi",
                    currency="TOMAN",
                    ts=ts,
                    last=_unit_to_toman(price, row.get("unit")),
                )
            )
    return quotes
