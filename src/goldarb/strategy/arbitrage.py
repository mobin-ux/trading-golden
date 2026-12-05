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


def _usable(obs: Observation, instrument: str) -> bool:
    key = {"gold_18k": "gold_18k", "paxg": "paxg_toman", "xaut": "xaut_toman"}[instrument]
    if obs.quality.get(key, "bad") == "bad":
        return False
    mid = {"gold_18k": obs.gold_18k, "paxg": obs.paxg_toman, "xaut": obs.xaut_toman}[instrument]
    return mid is not None and mid > 0 and _open(obs, instrument)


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


def assess(obs: Observation, portfolio: Portfolio, settings: Settings) -> dict:
    facts = level_facts(obs)
    dom = domestic_pure(obs)
    intl, _proxy = intl_pure(obs)
    cross = (dom / intl - 1.0) * 100.0 if dom and intl and intl > 0 else None
    open_venues = [name for name in VENUES if _usable(obs, name)]
    costs = {name: buy_cost(obs, name, settings) for name in open_venues}
    costs = {name: cost for name, cost in costs.items() if cost is not None and cost > 0}
    cheap = min(costs, key=costs.get) if costs else None
    rich = max(costs, key=costs.get) if costs else None
    held = [name for name in _held(portfolio) if _usable(obs, name)]
    margin = float(settings.strategy["margin_bps"]) / 10000
    best_gain = None
    best_from = None
    best_to = None
    for source in held:
        for target in costs:
            if target == source:
                continue
            gain = gram_gain(obs, source, target, settings)
            if gain is None:
                continue
            if best_gain is None or gain > best_gain:
                best_gain, best_from, best_to = gain, source, target
    clears = best_gain is not None and best_gain > margin
    return {
        "cross_pct": cross,
        "spot_pct": facts["bubble_free_pct"],
        "token_pct": facts["paxg_premium_pct"],
        "cheap": cheap,
        "rich": rich,
        "held": held,
        "move_from": best_from if clears else None,
        "move_to": best_to if clears else None,
        "gain_pct": None if best_gain is None else best_gain * 100.0,
        "clears": clears,
    }
