"""Relative-value decisions. A price gap is not a trade until it clears costs and the risk gates."""

from __future__ import annotations

import math

from goldarb.config import Settings
from goldarb.constants import OZ_GRAMS, PURITY_18K
from goldarb.models import Features, Leg, Observation, Portfolio, Signal

INTL = ("paxg", "xaut")


def inflation_bps(annual: float, horizon_bars: float, bar_seconds: int) -> float:
    years = max(horizon_bars, 0) * bar_seconds / (365.25 * 86400)
    return ((1 + annual) ** years - 1) * 10000


def _fee_rate(instrument: str, settings: Settings) -> float:
    costs = settings.costs
    if instrument == "gold_18k":
        return float(costs["domestic_fee_bps"]) / 10000
    return float(costs["nobitex_fee_bps"]) / 10000


def _touch(obs: Observation, instrument: str, side: str) -> float | None:
    table = {
        ("gold_18k", "buy"): obs.gold_18k_ask or obs.gold_18k,
        ("gold_18k", "sell"): obs.gold_18k_bid or obs.gold_18k,
        ("paxg", "buy"): obs.paxg_ask or obs.paxg_toman,
        ("paxg", "sell"): obs.paxg_bid or obs.paxg_toman,
        ("xaut", "buy"): obs.xaut_ask or obs.xaut_toman,
        ("xaut", "sell"): obs.xaut_bid or obs.xaut_toman,
    }
    return table[(instrument, side)]


def pure_gram_cost(obs: Observation, instrument: str, settings: Settings) -> float | None:
    ask = _touch(obs, instrument, "buy")
    if ask is None or ask <= 0:
        return None
    fee = 1 + _fee_rate(instrument, settings)
    if instrument == "gold_18k":
        return (ask / PURITY_18K) * fee
    return (ask / OZ_GRAMS) * fee


def venue_open(obs: Observation, instrument: str) -> bool:
    if instrument == "gold_18k":
        return obs.in_tehran_hours
    return True


def quality_ok(obs: Observation, instrument: str) -> bool:
    key = {"gold_18k": "gold_18k", "paxg": "paxg_toman", "xaut": "xaut_toman"}[instrument]
    return obs.quality.get(key, "bad") != "bad"


def available_venues(obs: Observation) -> list[str]:
    venues = []
    if obs.gold_18k and venue_open(obs, "gold_18k") and quality_ok(obs, "gold_18k"):
        venues.append("gold_18k")
    if (obs.paxg_toman or obs.paxg_ask) and quality_ok(obs, "paxg"):
        venues.append("paxg")
    if (obs.xaut_toman or obs.xaut_ask) and quality_ok(obs, "xaut"):
        venues.append("xaut")
    return venues


def cheapest(obs: Observation, settings: Settings, venues: list[str] | None = None) -> str | None:
    best = None
    best_cost = None
    for venue in venues if venues is not None else available_venues(obs):
        cost = pure_gram_cost(obs, venue, settings)
        if cost is None:
            continue
        if best_cost is None or cost < best_cost:
            best, best_cost = venue, cost
    return best


def holdings(portfolio: Portfolio) -> list[str]:
    found = []
    if portfolio.grams_18k > 1e-12:
        found.append("gold_18k")
    if portfolio.paxg_oz > 1e-12:
        found.append("paxg")
    if portfolio.xaut_oz > 1e-12:
        found.append("xaut")
    return found


def _round_trip_bps(settings: Settings, source: str | None, target: str) -> float:
    costs = settings.costs
    spreads = costs["half_spread_bps"]

    def one(name: str) -> float:
        key = "gold_18k" if name == "gold_18k" else name
        fee = costs["domestic_fee_bps"] if name == "gold_18k" else costs["nobitex_fee_bps"]
        return float(fee) + float(spreads.get(key, 15))

    total = one(target)
    if source:
        total += one(source)
    return total


def _confidence(feat: Features, obs: Observation, settings: Settings) -> float:
    entry = float(settings.strategy["entry_z"])
    score = 0.5
    if feat.z is not None:
        score += 0.25 * min(1.0, abs(feat.z) / entry)
    if any(value == "degraded" for value in obs.quality.values()):
        score *= 0.75
    if feat.x_proxy or obs.basis == "futures":
        score *= 0.65
    if feat.half_life is None:
        score *= 0.55
    trend = float(settings.strategy["vr_trend"])
    if feat.variance_ratio is not None and feat.variance_ratio > trend:
        score *= 0.75
    return max(0.05, min(0.95, score))


def _edge(feat: Features, settings: Settings, source: str | None, target: str, bar_seconds: int) -> tuple[float, float]:
    """Expected mean-reversion edge in bps after costs and the required margin. Also returns the horizon."""
    margin = float(settings.strategy["margin_bps"])
    if (
        feat.x is None
        or feat.theta is None
        or feat.phi is None
        or feat.phi <= 0
        or feat.phi >= 0.999
        or feat.half_life is None
    ):
        return -margin, float(settings.strategy["default_horizon_bars"])
    horizon = min(max(feat.half_life, 1.0), float(settings.strategy["max_horizon_bars"]))
    kappa = -math.log(feat.phi)
    move = abs(feat.x - feat.theta) * (1 - math.exp(-kappa * horizon))
    costs = _round_trip_bps(settings, source, target)
    return move * 10000 - costs, horizon


def _signal(action: str, legs: tuple[Leg, ...], feat: Features, obs: Observation, settings: Settings, edge: float, reasons: list[str], ts) -> Signal:
    near = float(settings.strategy.get("near_miss_z", 0.75))
    entry = float(settings.strategy["entry_z"])
    if feat.z is not None and near <= abs(feat.z) < entry:
        reasons.append(f"smaller discrepancy is visible (z={feat.z:.2f}) but it stays inside the entry band")
    if action in {"BUY", "SELL"}:
        reasons.append(
            "This is not a risk-free gap. Fees, the book, settlement, purity, and any futures or token basis can keep it open."
        )
    return Signal(
        action=action,
        legs=legs,
        confidence=_confidence(feat, obs, settings) if action in {"BUY", "SELL"} else 0.0,
        expected_edge_bps=edge,
        reasons=tuple(reasons),
        ts=ts,
    )


def _vol_fraction(feat: Features, settings: Settings) -> float:
    vol = feat.ewma_vol or 0.0
    target = float(settings.strategy["vol_target"])
    if vol <= 1e-8:
        return 1.0
    return max(0.0, min(1.0, target / vol))


def decide(
    feat: Features,
    obs: Observation,
    portfolio: Portfolio,
    settings: Settings,
    index: int,
) -> Signal:
    reasons: list[str] = list(feat.notes)
    if not feat.ready:
        return _signal("WAIT", (), feat, obs, settings, 0.0, reasons or ["warming up"], obs.ts)
    if any(obs.quality.get(name) == "bad" for name in ("gold_18k",) if obs.gold_18k is None):
        reasons.append("domestic 18k quote failed quality checks")
        return _signal("WAIT", (), feat, obs, settings, 0.0, reasons, obs.ts)

    held = holdings(portfolio)
    if portfolio.killed:
        legs = []
        if portfolio.grams_18k > 0 and venue_open(obs, "gold_18k"):
            legs.append(Leg("sell", "gold_18k", 1.0))
        if portfolio.paxg_oz > 0:
            legs.append(Leg("sell", "paxg", 1.0))
        if portfolio.xaut_oz > 0:
            legs.append(Leg("sell", "xaut", 1.0))
        reasons.append("gram-drawdown kill switch is latched")
        if legs:
            return _signal("SELL", tuple(legs), feat, obs, settings, 0.0, reasons, obs.ts)
        if held:
            reasons.append("kill switch wants cash, but the domestic session is closed")
        return _signal("WAIT", (), feat, obs, settings, 0.0, reasons, obs.ts)

    if index <= portfolio.cooldown_until:
        reasons.append("cooldown after the last fill")
        return _signal("HOLD", (), feat, obs, settings, 0.0, reasons, obs.ts)

    if obs.basis == "futures" and feat.x_proxy:
        reasons.append("spot gold is unavailable, so the futures print is shown and is not traded")
        if held:
            return _signal("HOLD", (), feat, obs, settings, 0.0, reasons, obs.ts)
        return _signal("WAIT", (), feat, obs, settings, 0.0, reasons, obs.ts)

    venues = available_venues(obs)
    if not venues:
        reasons.append("no venue passed the session and quality gates")
        return _signal("WAIT", (), feat, obs, settings, 0.0, reasons, obs.ts)
    target_cheap = cheapest(obs, settings, venues)
    entry = float(settings.strategy["entry_z"])
    fraction = _vol_fraction(feat, settings)
    if fraction <= 0.05:
        reasons.append("volatility scaling cut size below the floor")
        return _signal("WAIT", (), feat, obs, settings, 0.0, reasons, obs.ts)

    reversion_target = None
    if feat.z is not None and feat.z >= entry:
        intl = [name for name in INTL if name in venues]
        reversion_target = cheapest(obs, settings, intl) if intl else None
        reasons.append(f"cross-spread z={feat.z:.2f}: domestic gold is rich versus international")
    elif feat.z is not None and feat.z <= -entry:
        if "gold_18k" in venues:
            reversion_target = "gold_18k"
            reasons.append(f"cross-spread z={feat.z:.2f}: domestic gold is cheap versus international")
        else:
            reasons.append("domestic looks cheap, but the Tehran session is closed or the quote is bad")

    if reversion_target:
        source = next((name for name in held if name != reversion_target), None)
        if held and reversion_target in held and (source is None or source == reversion_target):
            reasons.append(f"already in {reversion_target}")
            return _signal("HOLD", (), feat, obs, settings, 0.0, reasons, obs.ts)
        blocked = [name for name in held if name != reversion_target and not venue_open(obs, name)]
        if blocked:
            reasons.append(f"switch needs to exit {', '.join(blocked)}, and that session is closed")
            return _signal("HOLD", (), feat, obs, settings, 0.0, reasons, obs.ts)
        edge, _horizon = _edge(feat, settings, source, reversion_target, obs.bar_seconds)
        margin = float(settings.strategy["margin_bps"])
        if edge > margin and (not held or source is not None):
            legs_list: list[Leg] = []
            for name in held:
                if name != reversion_target:
                    legs_list.append(Leg("sell", name, 1.0))
            if not held or legs_list:
                legs_list.append(Leg("buy", reversion_target, fraction))
                action = "BUY" if not held else "SELL"
                if feat.half_life:
                    reasons.append(f"OU half-life is {feat.half_life:.1f} bars")
                reasons.append(f"expected edge {edge:.1f} bps after costs, versus a {margin:.0f} bp margin")
                if feat.lead_lag_beta is not None and abs(feat.lead_lag_beta) < 0.5:
                    reasons.append(f"domestic looks sticky versus international gold (beta {feat.lead_lag_beta:.2f})")
                return _signal(action, tuple(legs_list), feat, obs, settings, edge, reasons, obs.ts)
        if held:
            reasons.append(f"mean reversion does not clear costs (edge {edge:.1f} bps)")
            return _signal("HOLD", (), feat, obs, settings, edge, reasons, obs.ts)

    if held:
        reasons.append("no switch clears the cost margin; keep the current metal")
        return _signal("HOLD", (), feat, obs, settings, 0.0, reasons, obs.ts)

    # Flat. Deploy into the cheapest venue unless waiting beats inflation.
    horizon = feat.half_life or float(settings.strategy["default_horizon_bars"])
    horizon = min(max(horizon, 1.0), float(settings.strategy["max_horizon_bars"]))
    drift = inflation_bps(settings.inflation_annual, horizon, obs.bar_seconds)
    waiting = 0.0
    if feat.momentum_x is not None and target_cheap == "gold_18k" and feat.momentum_x < 0:
        waiting = -feat.momentum_x * 10000
    if feat.momentum_x is not None and target_cheap in INTL and feat.momentum_x > 0:
        waiting = feat.momentum_x * 10000
    if waiting > drift:
        reasons.append(
            f"cash stays put: waiting is worth about {waiting:.1f} bps, above {drift:.1f} bps of Toman inflation over the horizon"
        )
        return _signal("HOLD", (), feat, obs, settings, waiting - drift, reasons, obs.ts)
    assert target_cheap is not None
    reasons.append(f"deploy into {target_cheap}, the cheapest pure gram after the fee")
    reasons.append(f"cash does not beat inflation here ({waiting:.1f} bps versus {drift:.1f} bps)")
    return _signal("BUY", (Leg("buy", target_cheap, fraction),), feat, obs, settings, drift, reasons, obs.ts)
