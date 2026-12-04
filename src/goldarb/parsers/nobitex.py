"""Pure Nobitex orderbook, stats, and UDF parsers.

Live check on 2026-12-04: v3 orderbook prices are Rial; UDF history prices are Toman.
USDTIRT orderbook and UDF returned Cloudflare 403 from this network. Stats did not.
"""

from __future__ import annotations

from datetime import datetime, timezone

from goldarb.models import BookLevel, RawQuote
from goldarb.numbers import parse_number, to_toman
from goldarb.parsers.timeutil import epoch_seconds


def _levels(rows: object, unit: str) -> tuple[BookLevel, ...]:
    if not isinstance(rows, list):
        return ()
    levels: list[BookLevel] = []
    for row in rows:
        if not isinstance(row, (list, tuple)) or len(row) < 2:
            continue
        price = parse_number(row[0])
        qty = parse_number(row[1])
        if price is None or qty is None or qty < 0:
            continue
        value = price if unit == "usd" else to_toman(price, unit)
        levels.append(BookLevel(price=value, qty=qty))
    return tuple(levels)


def parse_nobitex_orderbook(
    payload: dict,
    *,
    instrument: str,
    unit: str,
    source: str = "nobitex",
    fetched_at: datetime | None = None,
) -> RawQuote | None:
    if payload.get("status") not in {None, "ok"}:
        return None
    fetched_at = fetched_at or datetime.now(timezone.utc)
    bids = _levels(payload.get("bids"), unit)
    asks = _levels(payload.get("asks"), unit)
    last = parse_number(payload.get("lastTradePrice"))
    last_value = None if last is None else (last if unit == "usd" else to_toman(last, unit))
    ts = fetched_at
    if payload.get("lastUpdate"):
        ts = epoch_seconds(payload["lastUpdate"], millis=True)
    if not bids and not asks and last_value is None:
        return None
    return RawQuote(
        instrument=instrument,
        source=source,
        currency="USD" if unit == "usd" else "TOMAN",
        ts=ts,
        bid=bids[0].price if bids else None,
        ask=asks[0].price if asks else None,
        last=last_value,
        bids=bids,
        asks=asks,
    )


def parse_nobitex_stats(payload: dict, symbol_map: dict, fetched_at: datetime | None = None) -> list[RawQuote]:
    fetched_at = fetched_at or datetime.now(timezone.utc)
    stats = payload.get("stats", {})
    quotes: list[RawQuote] = []
    for key, spec in symbol_map.items():
        row = stats.get(key)
        if not isinstance(row, dict) or row.get("isClosed") is True:
            continue
        unit = spec["unit"]
        bid = parse_number(row.get("bestBuy"))
        ask = parse_number(row.get("bestSell"))
        last = parse_number(row.get("latest"))

        def conv(value: float | None) -> float | None:
            if value is None:
                return None
            return value if unit == "usd" else to_toman(value, unit)

        bid_v, ask_v, last_v = conv(bid), conv(ask), conv(last)
        if bid_v is None and ask_v is None and last_v is None:
            continue
        quotes.append(
            RawQuote(
                instrument=spec["instrument"],
                source="nobitex_stats",
                currency="USD" if unit == "usd" else "TOMAN",
                ts=fetched_at,
                bid=bid_v,
                ask=ask_v,
                last=last_v,
            )
        )
    return quotes


def parse_nobitex_udf(payload: dict, *, unit: str = "toman") -> list[dict]:
    if payload.get("s") not in {None, "ok"}:
        return []
    times = payload.get("t") or []
    closes = payload.get("c") or []
    volumes = payload.get("v") or []
    out = []
    for i, ts in enumerate(times):
        if i >= len(closes):
            continue
        close = parse_number(closes[i])
        if close is None:
            continue
        price = close if unit == "usd" else to_toman(close, unit)

        def col(name: str) -> float | None:
            series = payload.get(name) or []
            if i >= len(series):
                return None
            raw = parse_number(series[i])
            if raw is None:
                return None
            return raw if unit == "usd" else to_toman(raw, unit)

        volume = parse_number(volumes[i]) if i < len(volumes) else None
        out.append(
            {
                "ts": epoch_seconds(ts),
                "open": col("o"),
                "high": col("h"),
                "low": col("l"),
                "close": price,
                "volume": volume,
            }
        )
    return out
