"""XAU and PAXG quote parsers. Each function is pure."""

from __future__ import annotations

from datetime import datetime, timezone

from goldarb.models import BookLevel, RawQuote
from goldarb.numbers import parse_number
from goldarb.parsers.timeutil import epoch_seconds


def parse_swissquote(
    payload: list | dict,
    *,
    profile: str = "prime",
    fetched_at: datetime | None = None,
) -> RawQuote | None:
    fetched_at = fetched_at or datetime.now(timezone.utc)
    rows = payload if isinstance(payload, list) else [payload]
    if not rows or not isinstance(rows[0], dict):
        return None
    row = rows[0]
    profiles = row.get("spreadProfilePrices") or []
    chosen = None
    for item in profiles:
        if item.get("spreadProfile") == profile:
            chosen = item
            break
    if chosen is None and profiles:
        chosen = profiles[0]
    if not chosen:
        return None
    bid = parse_number(chosen.get("bid"))
    ask = parse_number(chosen.get("ask"))
    if bid is None or ask is None:
        return None
    ts = epoch_seconds(row["ts"], millis=True) if row.get("ts") else fetched_at
    return RawQuote(
        instrument="xau_usd",
        source="swissquote",
        currency="USD",
        ts=ts,
        bid=bid,
        ask=ask,
        last=(bid + ask) / 2.0,
    )


def parse_binance_bookticker(payload: dict, fetched_at: datetime | None = None) -> RawQuote | None:
    fetched_at = fetched_at or datetime.now(timezone.utc)
    bid = parse_number(payload.get("bidPrice"))
    ask = parse_number(payload.get("askPrice"))
    if bid is None or ask is None:
        return None
    bid_qty = parse_number(payload.get("bidQty")) or 0.0
    ask_qty = parse_number(payload.get("askQty")) or 0.0
    return RawQuote(
        instrument="paxg_usdt",
        source="binance",
        currency="USD",
        ts=fetched_at,
        bid=bid,
        ask=ask,
        last=(bid + ask) / 2.0,
        basis="paxg_proxy",
        bids=(BookLevel(bid, bid_qty),) if bid_qty else (),
        asks=(BookLevel(ask, ask_qty),) if ask_qty else (),
    )


def parse_yahoo_chart(payload: dict, fetched_at: datetime | None = None) -> RawQuote | None:
    """GC=F is a futures contract. The basis versus spot is flagged, not ignored."""
    fetched_at = fetched_at or datetime.now(timezone.utc)
    result = (payload.get("chart") or {}).get("result") or []
    if not result:
        return None
    meta = result[0].get("meta") or {}
    price = parse_number(meta.get("regularMarketPrice"))
    quote = ((result[0].get("indicators") or {}).get("quote") or [{}])[0]
    closes = [parse_number(item) for item in quote.get("close") or []]
    closes = [item for item in closes if item is not None]
    if price is None and closes:
        price = closes[-1]
    if price is None:
        return None
    stamps = result[0].get("timestamp") or []
    candidates = []
    if stamps:
        candidates.append(epoch_seconds(stamps[-1]))
    market_time = meta.get("regularMarketTime")
    if market_time not in (None, ""):
        try:
            candidates.append(epoch_seconds(market_time))
        except (TypeError, ValueError):
            pass
    ts = max(candidates) if candidates else fetched_at
    return RawQuote(
        instrument="xau_usd",
        source="yahoo",
        currency="USD",
        ts=ts,
        last=price,
        basis="futures",
    )


def parse_yahoo_history(payload: dict) -> list[dict]:
    result = (payload.get("chart") or {}).get("result") or []
    if not result:
        return []
    stamps = result[0].get("timestamp") or []
    quote = ((result[0].get("indicators") or {}).get("quote") or [{}])[0]
    rows = []
    for i, ts in enumerate(stamps):
        close = parse_number((quote.get("close") or [None])[i] if i < len(quote.get("close") or []) else None)
        if close is None:
            continue
        rows.append({"ts": epoch_seconds(ts), "close": close, "basis": "futures"})
    return rows


def parse_goldspot(payload: dict, fetched_at: datetime | None = None) -> RawQuote | None:
    """Public XAU/USD spot. This is the metal, not a token."""
    fetched_at = fetched_at or datetime.now(timezone.utc)
    if str(payload.get("symbol") or "XAU").upper() != "XAU":
        return None
    price = parse_number(payload.get("price"))
    if price is None:
        return None
    ts = fetched_at
    stamp = payload.get("updatedAt")
    if isinstance(stamp, str):
        try:
            ts = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
        except ValueError:
            ts = fetched_at
    return RawQuote(
        instrument="xau_usd",
        source="goldspot",
        currency="USD",
        ts=ts,
        last=price,
    )


def parse_goldapi(payload: dict, fetched_at: datetime | None = None) -> RawQuote | None:
    fetched_at = fetched_at or datetime.now(timezone.utc)
    price = parse_number(payload.get("price"))
    if price is None:
        return None
    ts = epoch_seconds(payload["timestamp"]) if payload.get("timestamp") else fetched_at
    return RawQuote(
        instrument="xau_usd",
        source="goldapi",
        currency="USD",
        ts=ts,
        bid=parse_number(payload.get("bid")),
        ask=parse_number(payload.get("ask")),
        last=price,
    )


def parse_metalsdev(payload: dict, fetched_at: datetime | None = None) -> RawQuote | None:
    fetched_at = fetched_at or datetime.now(timezone.utc)
    if payload.get("status") not in {None, "success"}:
        return None
    metals = payload.get("metals") or {}
    price = parse_number(metals.get("gold"))
    if price is None:
        price = parse_number(metals.get("XAU"))
    if price is None:
        return None
    ts = fetched_at
    stamp = payload.get("timestamp")
    if isinstance(stamp, str):
        try:
            ts = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
        except ValueError:
            ts = fetched_at
    return RawQuote(
        instrument="xau_usd",
        source="metalsdev",
        currency="USD",
        ts=ts,
        last=price,
    )
