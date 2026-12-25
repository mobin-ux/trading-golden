"""Bars and the observations the live loop and the backtest both trade on."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from goldarb.clock import in_tehran_session
from goldarb.config import Settings
from goldarb.models import InstrumentState, Observation


@dataclass(frozen=True)
class Bar:
    ts: datetime
    gold_18k: float
    usd_free: float
    usdt: float | None
    xau_usd: float
    paxg_toman: float
    xaut_toman: float | None
    emami: float | None
    mesghal: float | None
    paxg_usdt: float | None
    synthetic: bool = False
    bar_seconds: int = 86400
    origin: str = "history"


def _sided(mid: float | None, bps: float) -> tuple[float | None, float | None]:
    if mid is None or mid <= 0:
        return None, None
    half = bps / 10000
    return mid * (1 - half), mid * (1 + half)


def bar_observation(bar: Bar, settings: Settings) -> Observation:
    spreads = settings.costs["half_spread_bps"]
    g_bid, g_ask = _sided(bar.gold_18k, float(spreads["gold_18k"]))
    p_bid, p_ask = _sided(bar.paxg_toman, float(spreads["paxg"]))
    x_bid, x_ask = _sided(bar.xaut_toman, float(spreads["xaut"]))
    quality = {
        "gold_18k": "good",
        "usd_free": "good",
        "xau_usd": "good",
        "paxg_toman": "good",
        "emami": "good" if bar.emami else "bad",
        "mesghal": "good" if bar.mesghal else "bad",
        "usdt": "good" if bar.usdt else "bad",
        "xaut_toman": "good" if bar.xaut_toman else "bad",
        "paxg_usdt": "good" if bar.paxg_usdt else "bad",
    }
    return Observation(
        ts=bar.ts,
        gold_18k=bar.gold_18k,
        gold_18k_bid=g_bid,
        gold_18k_ask=g_ask,
        usd_free=bar.usd_free,
        usdt=bar.usdt,
        xau_usd=bar.xau_usd,
        paxg_toman=bar.paxg_toman,
        paxg_bid=p_bid,
        paxg_ask=p_ask,
        xaut_toman=bar.xaut_toman,
        xaut_bid=x_bid,
        xaut_ask=x_ask,
        emami=bar.emami,
        mesghal=bar.mesghal,
        paxg_usdt=bar.paxg_usdt,
        quality=quality,
        in_tehran_hours=in_tehran_session(
            bar.ts,
            timezone=settings.timezone,
            open_hm=settings.session_open,
            close_hm=settings.session_close,
            weekdays=settings.weekdays,
        ),
        synthetic=bar.synthetic,
        bar_seconds=bar.bar_seconds,
    )


def observation_from_payload(row: dict) -> Observation:
    """Rebuild a feature input from a stored tick, including the executable bid and ask."""
    from datetime import timezone

    stamp = datetime.fromisoformat(str(row["ts"]))
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=timezone.utc)
    quote_ts = row.get("xau_quote_ts")
    parsed = None
    if quote_ts:
        parsed = datetime.fromisoformat(str(quote_ts))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
    sources = tuple(part.strip() for part in str(row.get("xau_source") or "").split(",") if part.strip())
    quality = row.get("quality") if isinstance(row.get("quality"), dict) else {}
    return Observation(
        ts=stamp,
        gold_18k=row.get("gold_18k"),
        gold_18k_bid=row.get("gold_18k_bid"),
        gold_18k_ask=row.get("gold_18k_ask"),
        usd_free=row.get("usd_free"),
        usdt=row.get("usdt"),
        xau_usd=row.get("xau_usd"),
        paxg_toman=row.get("paxg_toman"),
        paxg_bid=row.get("paxg_bid"),
        paxg_ask=row.get("paxg_ask"),
        xaut_toman=row.get("xaut_toman"),
        xaut_bid=row.get("xaut_bid"),
        xaut_ask=row.get("xaut_ask"),
        emami=row.get("emami"),
        mesghal=row.get("mesghal"),
        paxg_usdt=row.get("paxg_usdt"),
        quality=quality,
        in_tehran_hours=bool(row.get("in_tehran_hours")),
        synthetic=bool(row.get("synthetic")),
        basis=row.get("basis"),
        xau_sources=sources,
        xau_quote_ts=parsed,
    )


def _mid(state: InstrumentState | None) -> float | None:
    if state is None or state.quality == "bad" or state.mid is None:
        return None
    return state.mid


def _side(state: InstrumentState | None, name: str) -> float | None:
    if state is None or state.quality == "bad":
        return None
    value = getattr(state, name)
    return value if value is not None else state.mid


def observation_from_states(states: dict[str, InstrumentState], ts: datetime, settings: Settings) -> Observation:
    books = {}
    for key, instrument in (("gold_18k", "gold_18k"), ("paxg", "paxg_toman"), ("xaut", "xaut_toman")):
        state = states.get(instrument)
        if state is not None:
            books[key] = (state.bids, state.asks)
    quality = {name: (states[name].quality if name in states else "bad") for name in settings.rules}
    xau = states.get("xau_usd")
    return Observation(
        ts=ts,
        gold_18k=_mid(states.get("gold_18k")),
        gold_18k_bid=_side(states.get("gold_18k"), "bid"),
        gold_18k_ask=_side(states.get("gold_18k"), "ask"),
        usd_free=_mid(states.get("usd_free")),
        usdt=_mid(states.get("usdt")),
        xau_usd=_mid(xau),
        paxg_toman=_mid(states.get("paxg_toman")),
        paxg_bid=_side(states.get("paxg_toman"), "bid"),
        paxg_ask=_side(states.get("paxg_toman"), "ask"),
        xaut_toman=_mid(states.get("xaut_toman")),
        xaut_bid=_side(states.get("xaut_toman"), "bid"),
        xaut_ask=_side(states.get("xaut_toman"), "ask"),
        emami=_mid(states.get("emami")),
        mesghal=_mid(states.get("mesghal")),
        paxg_usdt=_mid(states.get("paxg_usdt")),
        quality=quality,
        books=books,
        in_tehran_hours=in_tehran_session(
            ts,
            timezone=settings.timezone,
            open_hm=settings.session_open,
            close_hm=settings.session_close,
            weekdays=settings.weekdays,
        ),
        basis=None if xau is None else xau.basis,
        bar_seconds=int(settings.refresh_seconds),
        xau_sources=() if xau is None else xau.sources,
        xau_quote_ts=None if xau is None else xau.ts,
    )
