"""Turn a stored tick into durable, queryable price rows."""

from __future__ import annotations

from typing import Any

from goldarb.storage.snapshots import row_key

LEGS = (
    ("gold_18k", "gold_18k", "gold_18k_bid", "gold_18k_ask"),
    ("usd_free", "usd_free", None, None),
    ("usdt", "usdt", None, None),
    ("xau_usd", "xau_usd", None, None),
    ("paxg_toman", "paxg_toman", "paxg_bid", "paxg_ask"),
    ("xaut_toman", "xaut_toman", "xaut_bid", "xaut_ask"),
    ("paxg_usdt", "paxg_usdt", None, None),
    ("emami", "emami", None, None),
    ("mesghal", "mesghal", None, None),
)


def _number(value: object) -> float | None:
    if value is None or value == "":
        return None
    try:
        number = float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None
    return number if number == number else None


def price_rows(ts: str, origin: str, payload: dict[str, Any]) -> list[dict[str, Any]]:
    """One row per quoted instrument. Missing legs are left out."""
    quality = payload.get("quality") if isinstance(payload.get("quality"), dict) else {}
    rows: list[dict[str, Any]] = []
    for instrument, mid_key, bid_key, ask_key in LEGS:
        bid = _number(payload.get(bid_key)) if bid_key else None
        ask = _number(payload.get(ask_key)) if ask_key else None
        mid = _number(payload.get(mid_key))
        if mid is None and bid is not None and ask is not None and ask >= bid:
            mid = (bid + ask) / 2.0
        if mid is None and bid is None and ask is None:
            continue
        source = None
        basis = None
        quote_ts = None
        if instrument == "xau_usd":
            source = str(payload.get("xau_source") or "") or None
            basis = payload.get("basis")
            quote_ts = payload.get("xau_quote_ts")
        rows.append(
            {
                "ts": ts,
                "origin": origin,
                "instrument": instrument,
                "bid": bid,
                "ask": ask,
                "mid": mid,
                "quality": quality.get(instrument),
                "source": source,
                "basis": None if basis is None else str(basis),
                "quote_ts": None if quote_ts is None else str(quote_ts),
                "row_key": row_key(ts, origin, instrument),
            }
        )
    return rows
