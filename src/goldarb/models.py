"""Shared market and trading records."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any


@dataclass(frozen=True)
class BookLevel:
    price: float
    qty: float


@dataclass(frozen=True)
class RawQuote:
    """One provider's quote. IRR-family prices are already in Toman. USD quotes stay in USD."""

    instrument: str
    source: str
    currency: str
    ts: datetime
    bid: float | None = None
    ask: float | None = None
    last: float | None = None
    basis: str | None = None
    bids: tuple[BookLevel, ...] = ()
    asks: tuple[BookLevel, ...] = ()

    @property
    def mid(self) -> float | None:
        if self.bid is not None and self.ask is not None and self.ask >= self.bid:
            return (self.bid + self.ask) / 2.0
        return self.last if self.last is not None else self.bid or self.ask


@dataclass(frozen=True)
class InstrumentState:
    instrument: str
    currency: str
    quality: str
    bid: float | None = None
    ask: float | None = None
    mid: float | None = None
    ts: datetime | None = None
    sources: tuple[str, ...] = ()
    basis: str | None = None
    bids: tuple[BookLevel, ...] = ()
    asks: tuple[BookLevel, ...] = ()
    notes: tuple[str, ...] = ()


@dataclass
class ProviderStatus:
    name: str
    state: str
    detail: str = ""
    failures: int = 0
    latency_ms: float | None = None
    ts: datetime | None = None


@dataclass(frozen=True)
class Leg:
    side: str
    instrument: str
    fraction: float


@dataclass(frozen=True)
class Signal:
    action: str
    legs: tuple[Leg, ...]
    confidence: float
    expected_edge_bps: float
    reasons: tuple[str, ...]
    ts: datetime | None = None


@dataclass
class Portfolio:
    cash_toman: float
    grams_18k: float = 0.0
    paxg_oz: float = 0.0
    xaut_oz: float = 0.0
    peak_pure_grams: float = 0.0
    killed: bool = False
    cooldown_until: int = -1

    def pure_grams(self) -> float:
        from goldarb.constants import OZ_GRAMS, PURITY_18K

        return self.grams_18k * PURITY_18K + (self.paxg_oz + self.xaut_oz) * OZ_GRAMS


@dataclass(frozen=True)
class Fill:
    ts: datetime
    instrument: str
    side: str
    qty: float
    price: float
    fee_toman: float
    notional_toman: float
    cash_after: float
    pure_grams_after: float
    note: str = ""


@dataclass(frozen=True)
class Observation:
    ts: datetime
    gold_18k: float | None = None
    gold_18k_bid: float | None = None
    gold_18k_ask: float | None = None
    usd_free: float | None = None
    usdt: float | None = None
    xau_usd: float | None = None
    paxg_toman: float | None = None
    paxg_bid: float | None = None
    paxg_ask: float | None = None
    xaut_toman: float | None = None
    xaut_bid: float | None = None
    xaut_ask: float | None = None
    emami: float | None = None
    mesghal: float | None = None
    paxg_usdt: float | None = None
    quality: dict[str, str] = field(default_factory=dict)
    books: dict[str, tuple[tuple[BookLevel, ...], tuple[BookLevel, ...]]] = field(default_factory=dict)
    in_tehran_hours: bool = False
    synthetic: bool = False
    basis: str | None = None
    bar_seconds: int = 86400
    xau_sources: tuple[str, ...] = ()
    xau_quote_ts: datetime | None = None


@dataclass(frozen=True)
class Features:
    ready: bool
    x: float | None = None
    x_proxy: bool = False
    theta: float | None = None
    phi: float | None = None
    half_life: float | None = None
    z: float | None = None
    z_level: float | None = None
    theta_level: float | None = None
    sigma: float | None = None
    ewma_vol: float | None = None
    momentum_x: float | None = None
    corr: float | None = None
    lead_lag_beta: float | None = None
    variance_ratio: float | None = None
    fair_18k_free: float | None = None
    fair_18k_usdt: float | None = None
    bubble_free_pct: float | None = None
    bubble_usdt_pct: float | None = None
    implied_usd: float | None = None
    coin_bubble_pct: float | None = None
    paxg_premium_pct: float | None = None
    usdt_gap_pct: float | None = None
    dom_pure: float | None = None
    paxg_pure: float | None = None
    notes: tuple[str, ...] = ()


def dumps_signal(signal: Signal) -> dict[str, Any]:
    return {
        "action": signal.action,
        "confidence": signal.confidence,
        "expected_edge_bps": signal.expected_edge_bps,
        "reasons": list(signal.reasons),
        "legs": [
            {"side": leg.side, "instrument": leg.instrument, "fraction": leg.fraction}
            for leg in signal.legs
        ],
    }
