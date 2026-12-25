"""Gold-weight decisions. Capital moves only when the round trip adds pure grams after costs."""

from __future__ import annotations

from goldarb.config import Settings
from goldarb.constants import OZ_GRAMS, PURITY_18K
from goldarb.models import Features, Leg, Observation, Portfolio, Signal
from goldarb.analytics.scan import scan
from goldarb.strategy.arbitrage import gram_gain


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


def stake_fraction(gain: float, settings: Settings) -> float:
    """Full weight on a wide gap. A gap that only just clears costs takes a smaller slice."""
    margin = float(settings.strategy["margin_bps"]) / 10000
    if margin <= 0 or gain >= margin * 4:
        return 1.0
    if gain <= 0:
        return 0.35
    return max(0.35, min(1.0, gain / (margin * 4)))


def _confidence(feat: Features, obs: Observation, settings: Settings) -> float:
    entry = float(settings.strategy["entry_z"])
    score = 0.5
    z = feat.z_level if feat.z_level is not None else feat.z
    if z is not None:
        score += 0.25 * min(1.0, abs(z) / entry)
    bubble = feat.bubble_free_pct
    if bubble is not None and feat.x is not None and bubble * feat.x > 0:
        score += 0.1
    if any(value == "degraded" for value in obs.quality.values()):
        score *= 0.75
    if feat.x_proxy or obs.basis == "futures":
        score *= 0.65
    if feat.half_life is None and feat.z_level is None:
        score *= 0.55
    trend = float(settings.strategy["vr_trend"])
    if feat.variance_ratio is not None and feat.variance_ratio > trend:
        score *= 0.75
    return max(0.05, min(0.95, score))


def _signal(action: str, legs: tuple[Leg, ...], feat: Features, obs: Observation, settings: Settings, edge: float, reasons: list[str], ts) -> Signal:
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


def _analysis(feat: Features, plan: dict, reasons: list[str]) -> None:
    if plan["cross_pct"] is not None:
        side = "rich" if plan["cross_pct"] > 0 else "cheap"
        reasons.append(f"Tehran gold is {abs(plan['cross_pct']):.2f} percent {side} versus token gold")
    if plan["spot_pct"] is not None:
        side = "rich" if plan["spot_pct"] > 0 else "cheap"
        reasons.append(f"Tehran gold is {abs(plan['spot_pct']):.2f} percent {side} versus spot gold")
    if plan["token_pct"] is not None:
        side = "rich" if plan["token_pct"] > 0 else "cheap"
        reasons.append(f"token gold is {abs(plan['token_pct']):.2f} percent {side} versus spot gold")
    if feat.z_level is not None:
        reasons.append(f"level z={feat.z_level:.2f}")
    if feat.z is not None:
        reasons.append(f"cross-spread z={feat.z:.2f}")
    if (
        plan["spot_pct"] is not None
        and plan["cross_pct"] is not None
        and plan["spot_pct"] > 0
        and plan["cross_pct"] < 0
    ):
        reasons.append("Tehran is rich versus spot, but the token is richer still")


def _switch(feat, obs, portfolio, settings, plan, reasons) -> Signal | None:
    if not plan["clears"] or not plan["move_to"]:
        return None
    held = holdings(portfolio)
    target = str(plan["move_to"])
    gain_pct = float(plan["gain_pct"] or 0.0)
    # A gap that clears costs adds grams on the whole slice. Leaving metal in the rich venue gives that gain up.
    fraction = 1.0
    hurdle = float(plan.get("hurdle_bps") or settings.strategy["margin_bps"]) / 10000
    legs: list[Leg] = []
    for name in held:
        if name == target or not venue_open(obs, name) or not quality_ok(obs, name):
            continue
        gain = gram_gain(obs, name, target, settings)
        if gain is not None and gain > hurdle:
            legs.append(Leg("sell", name, fraction))
    if not legs:
        return None
    legs.append(Leg("buy", target, fraction))
    reasons.append(
        f"move {plan['move_from']} into {target}: the round trip adds {gain_pct:.2f} percent of gold weight after costs"
    )
    return _signal("SELL", tuple(legs), feat, obs, settings, gain_pct * 100, reasons, obs.ts)


def decide(
    feat: Features,
    obs: Observation,
    portfolio: Portfolio,
    settings: Settings,
    index: int,
    history: list[Observation] | None = None,
) -> Signal:
    reasons: list[str] = list(feat.notes)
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

    if obs.basis == "futures" and feat.x_proxy:
        reasons.append("spot gold is unavailable, so the futures print is shown and is not traded")
        if held:
            return _signal("HOLD", (), feat, obs, settings, 0.0, reasons, obs.ts)
        return _signal("WAIT", (), feat, obs, settings, 0.0, reasons, obs.ts)

    report = scan(obs, portfolio, settings, feat, history)
    plan = report["plan"]
    _analysis(feat, plan, reasons)
    if report.get("ranked_open"):
        reasons.append("open venues ranked by pure-gram cost: " + ", ".join(report["ranked_open"]))
    best = report.get("best_switch")
    if best and best.get("gain_bps") is not None:
        reasons.append(
            f"best switch {best['source']} to {best['target']} adds {best['gain_bps']:.1f} bp after costs"
        )
    if plan.get("hurdle_bps") is not None:
        reasons.append(f"switch needs more than {plan['hurdle_bps']:.0f} bp of gold weight after costs")
    if plan.get("fx_blocked"):
        reasons.append("token gap disagrees with spot gold while USDT is away from the free dollar")
    if plan.get("depth_blocked"):
        reasons.append("the visible book cannot fill the switch")
    if plan.get("awaiting_confirmation"):
        reasons.append("the cheaper gram is not confirmed on consecutive ticks")
    if index < portfolio.cooldown_until:
        reasons.append("cooldown after the last fill")
        return _signal("HOLD", (), feat, obs, settings, 0.0, reasons, obs.ts)

    switched = _switch(feat, obs, portfolio, settings, plan, reasons)
    if switched is not None:
        return switched

    if held:
        cheap_quoted = plan.get("cheap_quoted")
        if plan.get("session_blocked"):
            blocked = [name for name in held if not venue_open(obs, name)]
            reasons.append(f"switch needs to exit {', '.join(blocked) or ', '.join(held)}, and that session is closed")
        elif cheap_quoted in held:
            reasons.append(f"already in {cheap_quoted}, the cheaper pure gram")
            reasons.append("the other market does not add gold weight after costs")
        elif plan.get("wait_for") and plan["wait_for"] not in held:
            reasons.append(
                f"Tehran gold is cheaper, but that session is closed; keep {', '.join(held)} until the switch can fill"
            )
        else:
            gain = plan.get("gain_pct")
            hurdle = plan.get("hurdle_bps")
            hold = plan.get("hold_margin_bps")
            if gain is not None and hurdle is not None and hold is not None and hold < gain * 100 <= hurdle:
                reasons.append(
                    f"switch edge {gain:.2f} percent stays inside the entry band of {hurdle:.0f} bp"
                )
            else:
                reasons.append("the other market does not add gold weight after costs")
        edge = float(plan["gain_pct"] or 0.0)
        return _signal("HOLD", (), feat, obs, settings, edge, reasons, obs.ts)

    if plan.get("wait_for"):
        reasons.append(
            f"{plan['wait_for']} is the cheaper pure gram, but that session is closed; cash waits instead of buying the richer open venue"
        )
        return _signal("WAIT", (), feat, obs, settings, 0.0, reasons, obs.ts)

    if plan.get("confirmed") is False and plan["cheap"] is not None:
        reasons.append("cash waits until the cheaper gram is confirmed on consecutive ticks")
        return _signal("WAIT", (), feat, obs, settings, 0.0, reasons, obs.ts)

    if plan["cheap"] is None:
        if not feat.ready:
            return _signal("WAIT", (), feat, obs, settings, 0.0, reasons or ["warming up"], obs.ts)
        reasons.append("no venue passed the session and quality gates")
        return _signal("WAIT", (), feat, obs, settings, 0.0, reasons, obs.ts)

    reasons.append(f"deploy into {plan['cheap']}, the cheaper pure gram; cash does not add gold weight")
    return _signal("BUY", (Leg("buy", str(plan["cheap"]), 1.0),), feat, obs, settings, 0.0, reasons, obs.ts)
