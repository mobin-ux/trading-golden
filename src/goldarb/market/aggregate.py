"""Quote validation: ranges, crossed markets, staleness, jumps, and a median with MAD rejection."""

from __future__ import annotations

import math
from datetime import datetime

from goldarb.config import InstrumentRule
from goldarb.models import BookLevel, InstrumentState, RawQuote


def _reference(quote: RawQuote) -> float | None:
    return quote.mid


def mad_mask(values: list[float], z_max: float) -> list[bool]:
    """True means keep. Modified Z-score using MAD. A zero MAD keeps only the median cluster."""
    if not values:
        return []
    ordered = sorted(values)
    mid = ordered[len(ordered) // 2] if len(ordered) % 2 else (ordered[len(ordered) // 2 - 1] + ordered[len(ordered) // 2]) / 2
    deviations = sorted(abs(value - mid) for value in values)
    mad = deviations[len(deviations) // 2] if len(deviations) % 2 else (
        deviations[len(deviations) // 2 - 1] + deviations[len(deviations) // 2]
    ) / 2
    keep: list[bool] = []
    for value in values:
        if mad == 0:
            keep.append(abs(value - mid) <= 1e-9)
            continue
        score = 0.6745 * abs(value - mid) / mad
        keep.append(score <= z_max)
    if not any(keep):
        return [True] * len(values)
    return keep


def _median(values: list[float]) -> float:
    ordered = sorted(values)
    n = len(ordered)
    if n % 2:
        return ordered[n // 2]
    return (ordered[n // 2 - 1] + ordered[n // 2]) / 2


def screen_quotes(
    quotes: list[RawQuote],
    *,
    rule: InstrumentRule,
    asof: datetime,
    previous: float | None,
    mad_z: float,
) -> tuple[list[RawQuote], list[str]]:
    notes: list[str] = []
    fresh: list[RawQuote] = []
    for quote in quotes:
        ref = _reference(quote)
        if ref is None or ref <= 0:
            notes.append(f"{quote.source} missing price")
            continue
        if quote.bid is not None and quote.ask is not None and quote.bid > quote.ask:
            notes.append(f"{quote.source} crossed book")
            continue
        if not (rule.min <= ref <= rule.max):
            notes.append(f"{quote.source} outside sanity range")
            continue
        age = (asof - quote.ts).total_seconds()
        if age > rule.stale_seconds:
            notes.append(f"{quote.source} stale {int(age)}s")
            continue
        if previous is not None and previous > 0:
            jump = abs(math.log(ref / previous))
            if jump > rule.jump_log:
                notes.append(f"{quote.source} jump {jump:.3f}")
                continue
        fresh.append(quote)
    if len(fresh) >= 3:
        values = [quote.mid for quote in fresh if quote.mid is not None]
        mask = mad_mask(values, mad_z)
        kept = []
        for quote, ok in zip(fresh, mask):
            if ok:
                kept.append(quote)
            else:
                notes.append(f"{quote.source} MAD outlier")
        fresh = kept
    return fresh, notes


def collapse(
    instrument: str,
    currency: str,
    quotes: list[RawQuote],
    *,
    rule: InstrumentRule,
    asof: datetime,
    notes: list[str],
) -> InstrumentState:
    if not quotes:
        return InstrumentState(instrument=instrument, currency=currency, quality="bad", notes=tuple(notes))
    mids = [quote.mid for quote in quotes if quote.mid is not None]
    mid = _median(mids)
    bids = [quote.bid for quote in quotes if quote.bid is not None]
    asks = [quote.ask for quote in quotes if quote.ask is not None]
    bid = _median(bids) if bids else None
    ask = _median(asks) if asks else None
    if bid is not None and ask is not None and bid > ask:
        bid, ask = ask, bid
        notes.append("median bid/ask reordered")
    newest = max(quotes, key=lambda quote: quote.ts)
    basis = next((quote.basis for quote in quotes if quote.basis), None)
    book = max(quotes, key=lambda quote: len(quote.bids) + len(quote.asks))
    age = (asof - newest.ts).total_seconds()
    quality = "good"
    if len(quotes) == 1 or basis or age > rule.warn_seconds:
        quality = "degraded"
    if basis == "futures":
        quality = "degraded"
    return InstrumentState(
        instrument=instrument,
        currency=currency,
        quality=quality,
        bid=bid,
        ask=ask,
        mid=mid,
        ts=newest.ts,
        sources=tuple(dict.fromkeys(quote.source for quote in quotes)),
        basis=basis,
        bids=book.bids,
        asks=book.asks,
        notes=tuple(notes),
    )


def prefer_book(states: list[InstrumentState]) -> tuple[tuple[BookLevel, ...], tuple[BookLevel, ...]]:
    ranked = sorted(states, key=lambda state: len(state.bids) + len(state.asks), reverse=True)
    if not ranked:
        return (), ()
    return ranked[0].bids, ranked[0].asks
