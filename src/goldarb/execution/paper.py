"""Next-tick paper fills. Size is chosen from the arrival book, not from the signal bar."""

from __future__ import annotations

from goldarb.config import Settings
from goldarb.models import BookLevel, Fill, Leg, Observation, Portfolio, Signal


def walk_vwap(levels: tuple[BookLevel, ...], qty: float) -> tuple[float | None, float]:
    remaining = qty
    notional = 0.0
    filled = 0.0
    for level in levels:
        if remaining <= 1e-12:
            break
        take = min(level.qty, remaining)
        if take <= 0 or level.price <= 0:
            continue
        notional += take * level.price
        filled += take
        remaining -= take
    if filled <= 0:
        return None, 0.0
    return notional / filled, filled


def _fee_rate(instrument: str, settings: Settings) -> float:
    costs = settings.costs
    if instrument == "gold_18k":
        return float(costs["domestic_fee_bps"]) / 10000
    return float(costs["nobitex_fee_bps"]) / 10000


def _mins(instrument: str, settings: Settings) -> tuple[float, float]:
    costs = settings.costs
    notional = float(costs["min_notional_toman"])
    if settings.costs.get("enforce_exchange_minimums"):
        if instrument == "gold_18k":
            return notional, float(costs["exchange_min_gram_18k"])
        return notional, float(costs["exchange_min_oz"])
    if instrument == "gold_18k":
        return notional, float(costs["min_gram_18k"])
    return notional, float(costs["min_oz"])


def _position(portfolio: Portfolio, instrument: str) -> float:
    if instrument == "gold_18k":
        return portfolio.grams_18k
    if instrument == "paxg":
        return portfolio.paxg_oz
    return portfolio.xaut_oz


def _add(portfolio: Portfolio, instrument: str, qty: float) -> None:
    if instrument == "gold_18k":
        portfolio.grams_18k += qty
    elif instrument == "paxg":
        portfolio.paxg_oz += qty
    else:
        portfolio.xaut_oz += qty


def _touch(obs: Observation, instrument: str, side: str) -> float | None:
    if instrument == "gold_18k":
        return (obs.gold_18k_ask if side == "buy" else obs.gold_18k_bid) or obs.gold_18k
    if instrument == "paxg":
        return (obs.paxg_ask if side == "buy" else obs.paxg_bid) or obs.paxg_toman
    return (obs.xaut_ask if side == "buy" else obs.xaut_bid) or obs.xaut_toman


def _book(obs: Observation, instrument: str, side: str) -> tuple[BookLevel, ...]:
    book = obs.books.get(instrument)
    if not book:
        return ()
    return book[1] if side == "buy" else book[0]


def _venue_room(portfolio: Portfolio, obs: Observation, instrument: str, settings: Settings) -> float | None:
    """Extra base units allowed before the venue exceeds its share of gram wealth."""
    from goldarb.analytics.features import domestic_pure, intl_pure

    cap = float(settings.strategy["max_venue_weight"])
    # A full weight is the whole cash pile. Valuing that cash at the richer
    # market would stop the buy before the cheaper gold is fully accumulated.
    if cap >= 1:
        return None
    price = domestic_pure(obs) or intl_pure(obs)[0]
    if price is None or price <= 0:
        return None
    wealth = portfolio.pure_grams() + portfolio.cash_toman / price
    from goldarb.constants import OZ_GRAMS, PURITY_18K

    if instrument == "gold_18k":
        current = portfolio.grams_18k * PURITY_18K
        per_unit = PURITY_18K
    else:
        current = (_position(portfolio, instrument)) * OZ_GRAMS
        per_unit = OZ_GRAMS
    room_pure = cap * wealth - current
    if room_pure <= 0:
        return 0.0
    return room_pure / per_unit


def _apply_fill(portfolio: Portfolio, obs: Observation, instrument: str, side: str, qty: float, price: float, settings: Settings) -> Fill | None:
    min_notional, min_qty = _mins(instrument, settings)
    fee_rate = _fee_rate(instrument, settings)
    fixed = float(settings.costs["fixed_fee_toman"])
    if qty < min_qty:
        return None
    notional = qty * price
    fee = notional * fee_rate + fixed
    if side == "buy":
        cost = notional + fee
        if cost > portfolio.cash_toman + 1e-6 or notional < min_notional:
            return None
        portfolio.cash_toman -= cost
        _add(portfolio, instrument, qty)
    else:
        if qty > _position(portfolio, instrument) + 1e-9:
            return None
        proceeds = notional - fee
        if proceeds <= 0 or notional < min_notional:
            return None
        portfolio.cash_toman += proceeds
        _add(portfolio, instrument, -qty)
    return Fill(
        ts=obs.ts,
        instrument=instrument,
        side=side,
        qty=qty,
        price=price,
        fee_toman=fee,
        notional_toman=notional,
        cash_after=portfolio.cash_toman,
        pure_grams_after=portfolio.pure_grams(),
    )


def execute(portfolio: Portfolio, signal: Signal, obs: Observation, settings: Settings) -> list[Fill]:
    fills: list[Fill] = []
    ordered = [leg for leg in signal.legs if leg.side == "sell"] + [leg for leg in signal.legs if leg.side == "buy"]
    for leg in ordered:
        touch = _touch(obs, leg.instrument, leg.side)
        if touch is None or touch <= 0:
            continue
        if leg.side == "sell":
            qty = _position(portfolio, leg.instrument) * leg.fraction
            book = _book(obs, leg.instrument, "sell")
            price = touch
            if book:
                vwap, filled = walk_vwap(book, qty)
                if vwap is not None and filled > 0:
                    price, qty = vwap, min(qty, filled)
            fill = _apply_fill(portfolio, obs, leg.instrument, "sell", qty, price, settings)
        else:
            budget = portfolio.cash_toman * leg.fraction
            fee_rate = _fee_rate(leg.instrument, settings)
            fixed = float(settings.costs["fixed_fee_toman"])
            room = budget - fixed
            if room <= 0:
                continue
            qty = room / (touch * (1 + fee_rate))
            cap = _venue_room(portfolio, obs, leg.instrument, settings)
            if cap is not None:
                qty = min(qty, cap)
            book = _book(obs, leg.instrument, "buy")
            price = touch
            if book and qty > 0:
                vwap, filled = walk_vwap(book, qty)
                if vwap is not None and filled > 0:
                    price, qty = vwap, min(qty, filled)
            fill = _apply_fill(portfolio, obs, leg.instrument, "buy", qty, price, settings)
        if fill:
            fills.append(fill)
    grams = portfolio.pure_grams()
    if grams > portfolio.peak_pure_grams:
        portfolio.peak_pure_grams = grams
    peak = portfolio.peak_pure_grams
    if peak > 0 and (peak - grams) / peak >= float(settings.strategy["max_gram_drawdown"]):
        portfolio.killed = True
    return fills
