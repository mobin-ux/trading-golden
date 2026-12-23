"""Live market scan. Every refresh ranks the venues this book can trade and prices each switch after costs."""

from __future__ import annotations

from goldarb.config import Settings
from goldarb.models import Features, Observation, Portfolio
from goldarb.strategy.arbitrage import (
    VENUES,
    assess,
    buy_cost,
    depth_ok,
    entry_hurdle,
    gram_gain,
    sell_proceeds,
)

QUALITY_KEY = {"gold_18k": "gold_18k", "paxg": "paxg_toman", "xaut": "xaut_toman"}


def _open(obs: Observation, instrument: str) -> bool:
    if instrument == "gold_18k":
        return obs.in_tehran_hours
    return True


def _venue_row(obs: Observation, settings: Settings, instrument: str) -> dict:
    quality = obs.quality.get(QUALITY_KEY[instrument], "bad")
    buy = buy_cost(obs, instrument, settings)
    sell = sell_proceeds(obs, instrument, settings)
    quoted = quality != "bad" and buy is not None and sell is not None
    return {
        "venue": instrument,
        "quoted": quoted,
        "open": quoted and _open(obs, instrument),
        "quality": quality,
        "buy_cost": buy,
        "sell_proceeds": sell,
        "bid": {
            "gold_18k": obs.gold_18k_bid or obs.gold_18k,
            "paxg": obs.paxg_bid or obs.paxg_toman,
            "xaut": obs.xaut_bid or obs.xaut_toman,
        }[instrument],
        "ask": {
            "gold_18k": obs.gold_18k_ask or obs.gold_18k,
            "paxg": obs.paxg_ask or obs.paxg_toman,
            "xaut": obs.xaut_ask or obs.xaut_toman,
        }[instrument],
    }


def _switch_row(
    obs: Observation,
    settings: Settings,
    feat: Features | None,
    source: str,
    target: str,
    venues: dict[str, dict],
) -> dict:
    gain = gram_gain(obs, source, target, settings)
    hurdle = entry_hurdle(obs, settings, feat, source, target)
    blockers: list[str] = []
    if not venues[source]["quoted"] or not venues[target]["quoted"]:
        blockers.append("quality")
    if venues[source]["quoted"] and not venues[source]["open"]:
        blockers.append("session")
    if venues[target]["quoted"] and not venues[target]["open"]:
        blockers.append("session")
    if not depth_ok(obs, source, target):
        blockers.append("depth")
    if gain is None or gain <= hurdle:
        blockers.append("costs")
    return {
        "source": source,
        "target": target,
        "gain_bps": None if gain is None else gain * 10000.0,
        "hurdle_bps": hurdle * 10000.0,
        "clears": not blockers,
        "blockers": blockers,
    }


def scan(
    obs: Observation,
    portfolio: Portfolio,
    settings: Settings,
    feat: Features | None = None,
    history: list[Observation] | None = None,
) -> dict:
    """Rank Tehran 18k, PAXG, and XAUT, then say whether a switch adds pure grams now."""
    plan = assess(obs, portfolio, settings, feat, history)
    rows = [_venue_row(obs, settings, name) for name in VENUES]
    by_name = {row["venue"]: row for row in rows}
    ranked = sorted(
        (row for row in rows if row["buy_cost"] is not None),
        key=lambda row: row["buy_cost"],
    )
    for index, row in enumerate(ranked, start=1):
        row["rank"] = index
    for row in rows:
        row.setdefault("rank", None)
    switches = [
        _switch_row(obs, settings, feat, source, target, by_name)
        for source in VENUES
        for target in VENUES
        if source != target
    ]
    open_ranked = [row["venue"] for row in ranked if row["open"]]
    best = None
    held = set(plan["held"])
    for row in switches:
        if row["source"] not in held or not row["clears"]:
            continue
        if best is None or (row["gain_bps"] or -1e18) > (best["gain_bps"] or -1e18):
            best = row
    criteria = {
        "location_basis_pct": plan["cross_pct"],
        "spot_basis_pct": plan["spot_pct"],
        "token_basis_pct": plan["token_pct"],
        "usdt_gap_pct": None if feat is None else feat.usdt_gap_pct,
        "level_z": None if feat is None else feat.z_level,
        "short_z": None if feat is None else feat.z,
        "variance_ratio": None if feat is None else feat.variance_ratio,
        "momentum_x": None if feat is None else feat.momentum_x,
        "half_life": None if feat is None else feat.half_life,
        "hold_margin_bps": plan["hold_margin_bps"],
        "hurdle_bps": plan["hurdle_bps"],
        "confirm_bars": int(settings.strategy.get("confirm_bars") or 1),
        "confirmed": plan["confirmed"],
        "fx_blocked": plan["fx_blocked"],
        "depth_blocked": plan["depth_blocked"],
        "session_open": obs.in_tehran_hours,
        "slippage_bps": float(settings.strategy.get("slippage_bps") or 0.0),
        "domestic_fee_bps": float(settings.costs["domestic_fee_bps"]),
        "nobitex_fee_bps": float(settings.costs["nobitex_fee_bps"]),
    }
    if plan["clears"]:
        action = "switch"
    elif plan["wait_for"] and plan["wait_for"] not in held:
        action = "wait"
    elif held:
        action = "hold"
    elif plan["cheap"]:
        action = "deploy"
    else:
        action = "wait"
    return {
        "ts": obs.ts.isoformat(),
        "venues": rows,
        "ranked_open": open_ranked,
        "switches": switches,
        "best_switch": best,
        "criteria": criteria,
        "plan": plan,
        "action": action,
        "held": plan["held"],
    }
