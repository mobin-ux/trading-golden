"""Capital split that sums to the whole book. Weights come from the signal, costs, and vol."""

from __future__ import annotations

from goldarb.config import Settings
from goldarb.models import Features, Observation, Portfolio, Signal
from goldarb.strategy.arbitrage import entry_hurdle

BUCKETS = ("gold_18k", "intl", "usdt", "irt", "reserve")


def _vol_scale(feat: Features, settings: Settings) -> float:
    vol = feat.ewma_vol or 0.0
    target = float(settings.strategy["vol_target"])
    if vol <= 1e-12 or target <= 0:
        return 1.0
    return max(0.0, min(1.0, target / vol))


def _quality_factor(obs: Observation) -> float:
    flags = [obs.quality.get(name) for name in ("gold_18k", "xau_usd", "paxg_toman", "xaut_toman", "usd_free", "usdt")]
    present = [flag for flag in flags if flag]
    if not present:
        return 1.0
    if all(flag == "bad" for flag in present):
        return 0.0
    if obs.quality.get("gold_18k") == "degraded" or obs.quality.get("xau_usd") == "degraded":
        return 0.7
    if obs.quality.get("paxg_toman") == "degraded" and obs.quality.get("xaut_toman") != "good":
        return 0.7
    return 1.0


def _usdt_share(feat: Features, settings: Settings) -> float:
    """Share of idle rial to park in USDT. Zero unless USDT is cheap by more than the round trip."""
    gap = feat.usdt_gap_pct
    if gap is None:
        return 0.0
    costs = settings.costs
    fee = float(costs["nobitex_fee_bps"])
    half = float(costs["half_spread_bps"].get("usdt", 8))
    round_trip = (fee + 2 * half) / 100.0
    cheap = -float(gap) - round_trip
    if cheap <= 0 or round_trip <= 0:
        return 0.0
    return min(1.0, cheap / round_trip)


def _mark(obs: Observation, portfolio: Portfolio) -> tuple[float, float, float, float, float]:
    gold_px = obs.gold_18k_bid or obs.gold_18k or 0.0
    paxg_px = obs.paxg_bid or obs.paxg_toman or 0.0
    xaut_px = obs.xaut_bid or obs.xaut_toman or 0.0
    gold = max(portfolio.grams_18k, 0.0) * max(gold_px, 0.0)
    paxg = max(portfolio.paxg_oz, 0.0) * max(paxg_px, 0.0)
    xaut = max(portfolio.xaut_oz, 0.0) * max(xaut_px, 0.0)
    cash = max(portfolio.cash_toman, 0.0)
    return gold, paxg, xaut, cash, gold + paxg + xaut + cash


def allocate(obs: Observation, feat: Features, portfolio: Portfolio, signal: Signal, settings: Settings) -> list[dict]:
    """Target toman amounts. The five buckets sum to marked wealth, which is 100% of capital."""
    gold, paxg, xaut, cash, total = _mark(obs, portfolio)
    if total <= 0:
        return _rows({"gold_18k": 0, "intl": 0, "usdt": 0, "irt": 0, "reserve": 0}, total, obs, feat, signal, settings, gold, paxg + xaut, cash)

    gold_t, paxg_t, xaut_t, cash_t = gold, paxg, xaut, cash
    cap = float(settings.strategy["max_venue_weight"]) * total
    if signal.legs and not portfolio.killed:
        for leg in signal.legs:
            if leg.side != "sell":
                continue
            if leg.instrument == "gold_18k":
                moved = gold_t * leg.fraction
                gold_t -= moved
                cash_t += moved
            elif leg.instrument == "paxg":
                moved = paxg_t * leg.fraction
                paxg_t -= moved
                cash_t += moved
            elif leg.instrument == "xaut":
                moved = xaut_t * leg.fraction
                xaut_t -= moved
                cash_t += moved
        for leg in signal.legs:
            if portfolio.killed or leg.side != "buy" or cash_t <= 0:
                continue
            spend = cash_t * max(0.0, min(1.0, leg.fraction))
            if leg.instrument == "gold_18k":
                spend = min(spend, max(0.0, cap - gold_t))
                gold_t += spend
            elif leg.instrument == "paxg":
                spend = min(spend, max(0.0, cap - (paxg_t + xaut_t)))
                paxg_t += spend
            elif leg.instrument == "xaut":
                spend = min(spend, max(0.0, cap - (paxg_t + xaut_t)))
                xaut_t += spend
            else:
                continue
            cash_t -= spend

    scale = _vol_scale(feat, settings) * _quality_factor(obs)
    if portfolio.killed or (not feat.ready and not signal.legs):
        scale = 0.0
    reserve = cash_t * (1.0 - scale)
    idle = cash_t - reserve
    usdt = idle * _usdt_share(feat, settings)
    irt = idle - usdt
    amounts = {
        "gold_18k": gold_t,
        "intl": paxg_t + xaut_t,
        "usdt": usdt,
        "irt": irt,
        "reserve": reserve,
    }
    return _rows(amounts, total, obs, feat, signal, settings, gold, paxg + xaut, cash)


def _rows(
    amounts: dict[str, float],
    total: float,
    obs: Observation,
    feat: Features,
    signal: Signal,
    settings: Settings,
    gold_now: float,
    intl_now: float,
    cash_now: float,
) -> list[dict]:
    cleaned = {name: max(0.0, float(amounts.get(name, 0.0))) for name in BUCKETS}
    gross = sum(cleaned.values())
    if gross <= 0:
        cleaned = {name: 0.0 for name in BUCKETS}
        cleaned["reserve"] = total if total > 0 else 0.0
        gross = sum(cleaned.values()) or 1.0
    if total > 0 and abs(gross - total) > 1e-6:
        cleaned["reserve"] += total - gross
        cleaned["reserve"] = max(0.0, cleaned["reserve"])
        gross = sum(cleaned.values())
    weights = {name: (cleaned[name] / gross if gross else 0.0) for name in BUCKETS}
    # Keep the displayed toman amounts on the wealth total.
    base = total if total > 0 else gross
    toman = {name: round(weights[name] * base, 2) for name in BUCKETS}
    drift = round(base - sum(toman.values()), 2)
    largest = max(BUCKETS, key=lambda name: toman[name])
    toman[largest] = round(toman[largest] + drift, 2)
    weight_sum = sum(weights.values()) or 1.0
    weights = {name: weights[name] / weight_sum for name in BUCKETS}

    current = {"gold_18k": gold_now, "intl": intl_now, "usdt": 0.0, "irt": cash_now, "reserve": 0.0}
    spent = (
        cleaned["gold_18k"] > gold_now + 1
        or cleaned["intl"] > intl_now + 1
        or cleaned["usdt"] > 1
    )
    margin = entry_hurdle(obs, settings, feat) * 10000
    risk = _risk(feat, settings)
    trigger = f"change when a round trip adds more than {margin:.0f} bp of gold weight after costs"
    edge = signal.expected_edge_bps if signal.action in {"BUY", "SELL"} else None
    rows = []
    for name in BUCKETS:
        action = _action(name, current[name], cleaned[name], spent=spent)
        rows.append(
            {
                "bucket": name,
                "action": action,
                "weight": round(weights[name], 6),
                "amount_toman": toman[name],
                "reason": _reason(name, action, feat, signal, obs),
                "entry": _entry(name, action, obs),
                "exit": _exit(name, obs, feat),
                "edge_bps": edge if action in {"buy", "sell"} else None,
                "risk": risk,
                "trigger": trigger,
            }
        )
    return rows


def _action(name: str, now: float, target: float, *, spent: bool = False) -> str:
    if name == "reserve":
        return "wait" if target > 1 else "hold"
    if target > now + 1:
        return "buy"
    # Idle rial that the book simply cannot spend yet is a reserve, not a sale.
    if name == "irt" and now > target + 1 and not spent:
        return "wait"
    if now > target + 1 and now > 1:
        return "sell"
    if target > 1:
        return "hold"
    return "wait"


def _entry(name: str, action: str, obs: Observation) -> float | None:
    if action not in {"buy", "sell"}:
        return None
    if name == "gold_18k":
        return obs.gold_18k_ask if action == "buy" else obs.gold_18k_bid or obs.gold_18k
    if name == "intl":
        if action == "buy":
            return obs.paxg_ask or obs.paxg_toman or obs.xaut_ask or obs.xaut_toman
        return obs.paxg_bid or obs.paxg_toman or obs.xaut_bid or obs.xaut_toman
    if name == "usdt":
        return obs.usdt
    return None


def _exit(name: str, obs: Observation, feat: Features) -> float | None:
    if name == "gold_18k":
        return feat.fair_18k_free or feat.fair_18k_usdt
    if name == "intl":
        fx = obs.usdt or obs.usd_free
        if obs.xau_usd and fx:
            return obs.xau_usd * fx
        return obs.xau_usd
    if name == "usdt":
        return obs.usd_free
    return None


def _risk(feat: Features, settings: Settings) -> str:
    vol = feat.ewma_vol
    target = float(settings.strategy["vol_target"])
    drawdown = float(settings.strategy["max_gram_drawdown"])
    if vol is None:
        return f"volatility is not estimated yet; the gram drawdown gate is {drawdown:.0%}"
    return f"spread volatility {vol:.4f} versus a {target:.4f} target; gram drawdown gate {drawdown:.0%}"


def _reason(name: str, action: str, feat: Features, signal: Signal, obs: Observation) -> str:
    if not feat.ready and name == "reserve":
        return "warming up; unspent cash stays in reserve until the spread is estimated"
    if portfolio_killed_reason(name, action, signal):
        return "gram-drawdown kill switch wants cash"
    if name == "gold_18k" and action == "buy":
        return "domestic gold is the cheaper pure gram after fees, so buy the 18k gram. This is not a risk-free gap."
    if name == "gold_18k" and action == "sell":
        return "domestic gold is rich versus the token after costs, so sell the 18k gram. This is not a risk-free gap."
    if name == "intl" and action == "buy":
        return "the token is the cheaper pure gram after fees, so buy Nobitex gold. This is not a risk-free gap."
    if name == "intl" and action == "sell":
        return "the token is rich versus Tehran after costs, so sell it. This is not a risk-free gap."
    if name == "usdt" and action == "buy":
        return "USDT is cheaper than the free dollar by more than the Nobitex round trip, so park idle rial in USDT"
    if name == "irt" and action == "sell":
        return "rial cash is spent on the cheaper metal or on USDT when that clears the cost gate"
    if name == "irt" and action in {"hold", "buy"}:
        return "USDT is not cheap versus the free dollar after costs, so idle cash stays in rial"
    if name == "reserve" and action == "wait":
        if not feat.ready:
            return "warming up; unspent cash stays in reserve until the spread is estimated"
        return "volatility or quote quality cuts the amount that can be spent, so this share stays unspent"
    if name in {"gold_18k", "intl"} and action == "hold":
        return "the switch does not clear fees and the spread, so keep the metal already held"
    if action == "wait":
        return "no capital is assigned here on this tick"
    return "keep the current mix"


def portfolio_killed_reason(name: str, action: str, signal: Signal) -> bool:
    return action == "sell" and any("kill switch" in reason for reason in signal.reasons) and name in {"gold_18k", "intl"}
