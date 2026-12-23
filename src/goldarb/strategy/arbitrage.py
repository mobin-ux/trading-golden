"""Gold-weight arbitrage. A move is worth taking only when it adds pure grams after costs."""

from __future__ import annotations

from goldarb.analytics.features import domestic_pure, intl_pure, level_facts
from goldarb.config import Settings
from goldarb.constants import OZ_GRAMS, PURITY_18K
from goldarb.models import Observation, Portfolio

VENUES = ("gold_18k", "paxg", "xaut")


def _fee(instrument: str, settings: Settings) -> float:
    costs = settings.costs
    bps = costs["domestic_fee_bps"] if instrument == "gold_18k" else costs["nobitex_fee_bps"]
    return float(bps) / 10000


def _open(obs: Observation, instrument: str) -> bool:
    if instrument == "gold_18k":
        return obs.in_tehran_hours
    return True


def _quoted(obs: Observation, instrument: str) -> bool:
    key = {"gold_18k": "gold_18k", "paxg": "paxg_toman", "xaut": "xaut_toman"}[instrument]
    if obs.quality.get(key, "bad") == "bad":
        return False
    mid = {"gold_18k": obs.gold_18k, "paxg": obs.paxg_toman, "xaut": obs.xaut_toman}[instrument]
    return mid is not None and mid > 0


def _usable(obs: Observation, instrument: str) -> bool:
    return _quoted(obs, instrument) and _open(obs, instrument)


def _price(obs: Observation, instrument: str, side: str, settings: Settings) -> float | None:
    explicit = {
        ("gold_18k", "buy"): obs.gold_18k_ask,
        ("gold_18k", "sell"): obs.gold_18k_bid,
        ("paxg", "buy"): obs.paxg_ask,
        ("paxg", "sell"): obs.paxg_bid,
        ("xaut", "buy"): obs.xaut_ask,
        ("xaut", "sell"): obs.xaut_bid,
    }[(instrument, side)]
    if explicit is not None and explicit > 0:
        return explicit
    mid = {"gold_18k": obs.gold_18k, "paxg": obs.paxg_toman, "xaut": obs.xaut_toman}[instrument]
    if mid is None or mid <= 0:
        return None
    hair = float(settings.costs["half_spread_bps"].get(instrument, 15)) / 10000
    return mid * (1 + hair) if side == "buy" else mid * (1 - hair)


def _per_pure_gram(price: float, instrument: str, fee: float) -> float:
    unit = PURITY_18K if instrument == "gold_18k" else OZ_GRAMS
    return price / unit * fee


def buy_cost(obs: Observation, instrument: str, settings: Settings) -> float | None:
    price = _price(obs, instrument, "buy", settings)
    if price is None:
        return None
    return _per_pure_gram(price, instrument, 1 + _fee(instrument, settings))


def sell_proceeds(obs: Observation, instrument: str, settings: Settings) -> float | None:
    price = _price(obs, instrument, "sell", settings)
    if price is None:
        return None
    return _per_pure_gram(price, instrument, 1 - _fee(instrument, settings))


def gram_gain(obs: Observation, source: str, target: str, settings: Settings) -> float | None:
    """Extra pure grams gained per pure gram moved. Positive adds gold weight."""
    proceeds = sell_proceeds(obs, source, settings)
    cost = buy_cost(obs, target, settings)
    if proceeds is None or cost is None or cost <= 0:
        return None
    return proceeds / cost - 1.0


def _held(portfolio: Portfolio) -> list[str]:
    found = []
    if portfolio.grams_18k > 1e-12:
        found.append("gold_18k")
    if portfolio.paxg_oz > 1e-12:
        found.append("paxg")
    if portfolio.xaut_oz > 1e-12:
        found.append("xaut")
    return found


def _best_move(obs: Observation, sources: list[str], targets: dict[str, float], settings: Settings):
    best_gain = None
    best_from = None
    best_to = None
    for source in sources:
        for target in targets:
            if target == source:
                continue
            gain = gram_gain(obs, source, target, settings)
            if gain is None:
                continue
            if best_gain is None or gain > best_gain:
                best_gain, best_from, best_to = gain, source, target
    return best_gain, best_from, best_to


def assess(obs: Observation, portfolio: Portfolio, settings: Settings) -> dict:
    """Executable gold-weight plan, plus the international gap even when Tehran is shut."""
    facts = level_facts(obs)
    dom = domestic_pure(obs)
    intl, _proxy = intl_pure(obs)
    cross = (dom / intl - 1.0) * 100.0 if dom and intl and intl > 0 else None
    quoted = [name for name in VENUES if _quoted(obs, name)]
    open_venues = [name for name in quoted if _open(obs, name)]
    quoted_costs = {name: buy_cost(obs, name, settings) for name in quoted}
    quoted_costs = {name: cost for name, cost in quoted_costs.items() if cost is not None and cost > 0}
    costs = {name: cost for name, cost in quoted_costs.items() if name in open_venues}
    cheap = min(costs, key=costs.get) if costs else None
    rich = max(costs, key=costs.get) if costs else None
    cheap_quoted = min(quoted_costs, key=quoted_costs.get) if quoted_costs else None
    held = _held(portfolio)
    tradable_held = [name for name in held if name in costs]
    margin = float(settings.strategy["margin_bps"]) / 10000
    best_gain, best_from, best_to = _best_move(obs, tradable_held, costs, settings)
    clears = best_gain is not None and best_gain > margin
    blocked_gain, blocked_from, blocked_to = _best_move(
        obs,
        [name for name in held if name not in tradable_held],
        costs,
        settings,
    )
    session_blocked = (not clears) and blocked_gain is not None and blocked_gain > margin
    wait_for = None
    if cheap_quoted and cheap and cheap_quoted not in costs and cheap_quoted in quoted_costs:
        closed_cost = quoted_costs[cheap_quoted]
        open_cost = costs[cheap]
        if closed_cost > 0 and open_cost / closed_cost - 1.0 > margin:
            wait_for = cheap_quoted
    shown_gain = best_gain if best_gain is not None else blocked_gain
    return {
        "cross_pct": cross,
        "spot_pct": facts["bubble_free_pct"],
        "token_pct": facts["paxg_premium_pct"],
        "cheap": cheap,
        "cheap_quoted": cheap_quoted,
        "rich": rich,
        "held": held,
        "wait_for": wait_for,
        "session_blocked": session_blocked,
        "move_from": best_from if clears else (blocked_from if session_blocked else None),
        "move_to": best_to if clears else (blocked_to if session_blocked else None),
        "gain_pct": None if shown_gain is None else shown_gain * 100.0,
        "clears": clears,
    }
