"""Taban Gohar 18k gram. The page writes the live print into #gram18_price_now."""

from __future__ import annotations

import re
from datetime import datetime, timezone

from goldarb.models import RawQuote
from goldarb.numbers import parse_number

# A full toman-per-gram print. The static HTML often shows a shortened stale figure.
_MIN_TOMAN = 1_000_000
_ELEMENT = re.compile(r"""id=["']gram18_price_now["'][^>]*>([^<]*)""", re.IGNORECASE)


def _quote(price: float, ts: datetime) -> RawQuote:
    return RawQuote(
        instrument="gold_18k",
        source="tabangohar",
        currency="TOMAN",
        ts=ts,
        last=price,
    )


def parse_tabangohar_html(html: str, fetched_at: datetime | None = None) -> RawQuote | None:
    """Read #gram18_price_now. A shortened figure such as 26,659 is not a toman gram price."""
    match = _ELEMENT.search(html or "")
    if not match:
        return None
    price = parse_number(match.group(1).replace("تومان", ""))
    if price is None or price < _MIN_TOMAN:
        return None
    return _quote(price, fetched_at or datetime.now(timezone.utc))


def parse_tabangohar_live(payload: object, fetched_at: datetime | None = None) -> RawQuote | None:
    """The value the page itself copies into #gram18_price_now. Field c is toman per gram."""
    if not isinstance(payload, dict):
        return None
    price = parse_number(payload.get("c"))
    if price is None or price < _MIN_TOMAN:
        return None
    return _quote(price, fetched_at or datetime.now(timezone.utc))
