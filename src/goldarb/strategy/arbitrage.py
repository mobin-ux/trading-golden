"""Gold-weight arbitrage. A move is worth taking only when it adds pure grams after costs."""

from __future__ import annotations

from goldarb.analytics.features import domestic_pure, intl_pure, level_facts
from goldarb.config import Settings
from goldarb.constants import OZ_GRAMS, PURITY_18K
from goldarb.models import Features, Observation, Portfolio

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


def _best_move(
    obs: Observation,
    sources: list[str],
    targets: dict[str, float],
    settings: Settings,
    feat: Features | None = None,
):
    best_gain = None
    best_from = None
    best_to = None
    best_clear = None
    clear_from = None
    clear_to = None
    clear_hurdle = None
    for source in sources:
        for target in targets:
            if target == source:
                continue
            gain = gram_gain(obs, source, target, settings)
            if gain is None:
                continue
            hurdle = entry_hurdle(obs, settings, feat, source, target)
            if best_gain is None or gain > best_gain:
                best_gain, best_from, best_to = gain, source, target
            if gain > hurdle and (best_clear is None or gain > best_clear):
                best_clear, clear_from, clear_to, clear_hurdle = gain, source, target, hurdle
    if best_clear is not None:
        return best_clear, clear_from, clear_to, clear_hurdle, True
    chosen_hurdle = None
    if best_from and best_to:
        chosen_hurdle = entry_hurdle(obs, settings, feat, best_from, best_to)
    return best_gain, best_from, best_to, chosen_hurdle, False


def _has_book(obs: Observation, instrument: str) -> bool:
    book = obs.books.get(instrument)
    if not book:
        return False
    bids, asks = book
    return any(level.price > 0 and level.qty > 0 for level in (*bids, *asks))


def _leg_unreliable(obs: Observation, instrument: str) -> bool:
    """A Nobitex book is the fill price. Single-source token quotes with a book stay usable."""
    key = {"gold_18k": "gold_18k", "paxg": "paxg_toman", "xaut": "xaut_toman"}[instrument]
    quality = obs.quality.get(key, "bad")
    if quality == "bad":
        return True
    if quality != "degraded":
        return False
    if instrument == "gold_18k":
        return True
    return not _has_book(obs, instrument)


def entry_hurdle(
    obs: Observation,
    settings: Settings,
    feat: Features | None = None,
    source: str | None = None,
    target: str | None = None,
) -> float:
    """Entry edge after costs. Slippage stays inside the band. Unreliable legs raise it."""
    strategy = settings.strategy
    hold = float(strategy["margin_bps"]) / 10000
    hurdle = max(hold, float(strategy.get("entry_margin_bps") or strategy["margin_bps"]) / 10000)
    hurdle += float(strategy.get("slippage_bps") or 0.0) / 10000
    legs = [name for name in (source, target) if name]
    if legs:
        unreliable = any(_leg_unreliable(obs, name) for name in legs)
    else:
        unreliable = obs.quality.get("gold_18k") == "degraded" or any(
            obs.quality.get(name) == "degraded" and not _has_book(obs, venue)
            for name, venue in (("paxg_toman", "paxg"), ("xaut_toman", "xaut"))
        )
    if unreliable:
        hurdle *= float(strategy.get("degraded_margin_mult") or 1.0)
    gap = None
    if feat is not None and feat.usdt_gap_pct is not None:
        gap = abs(float(feat.usdt_gap_pct))
    elif obs.usdt and obs.usd_free and obs.usd_free > 0:
        gap = abs(obs.usdt / obs.usd_free - 1.0) * 100.0
    widen = float(strategy.get("usdt_gap_widen_pct") or 0.0)
    token_leg = (not legs) or any(name in {"paxg", "xaut"} for name in legs)
    if token_leg and gap is not None and widen > 0 and gap >= widen:
        hurdle *= float(strategy.get("usdt_gap_margin_mult") or 1.0)
    if (
        feat is not None
        and feat.variance_ratio is not None
        and feat.momentum_x is not None
        and feat.x is not None
        and feat.variance_ratio > float(strategy["vr_trend"])
        and feat.momentum_x * feat.x > 0
    ):
        hurdle *= float(strategy.get("trend_margin_mult") or 1.0)
    return hurdle


def _book_side(obs: Observation, instrument: str, side: str) -> bool:
    book = obs.books.get(instrument)
    if not book:
        return True
    bids, asks = book
    # Tehran 18k is a shop quote, not an order book. An empty ladder there is missing depth, not a zero book.
    if instrument == "gold_18k" and not bids and not asks:
        return True
    levels = bids if side == "sell" else asks
    return any(level.price > 0 and level.qty > 0 for level in levels)


def depth_ok(obs: Observation, source: str | None, target: str | None) -> bool:
    """A visible book with no size on the needed side cannot fill the switch."""
    if source and not _book_side(obs, source, "sell"):
        return False
    if target and not _book_side(obs, target, "buy"):
        return False
    return True


def fx_disagrees(obs: Observation, settings: Settings, cross: float | None, spot: float | None) -> bool:
    """A token gap that points the other way from spot, while USDT is away from cash dollars, is an FX event."""
    if cross is None or spot is None or cross == 0 or spot == 0:
        return False
    if obs.quality.get("xau_usd") == "bad" or obs.quality.get("usd_free") == "bad":
        return False
    gap = None
    if obs.usdt and obs.usd_free and obs.usd_free > 0:
        gap = abs(obs.usdt / obs.usd_free - 1.0) * 100.0
    widen = float(settings.strategy.get("usdt_gap_widen_pct") or 0.0)
    return gap is not None and widen > 0 and gap >= widen and cross * spot < 0


def _raw_assess(obs: Observation, portfolio: Portfolio, settings: Settings, feat: Features | None = None) -> dict:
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
    hold_margin = float(settings.strategy["margin_bps"]) / 10000
    hurdle = entry_hurdle(obs, settings, feat)
    best_gain, best_from, best_to, move_hurdle, clears = _best_move(obs, tradable_held, costs, settings, feat)
    if move_hurdle is not None:
        hurdle = move_hurdle
    blocked_gain, blocked_from, blocked_to, blocked_hurdle, blocked_clears = _best_move(
        obs,
        [name for name in held if name not in tradable_held],
        costs,
        settings,
        feat,
    )
    session_blocked = (not clears) and blocked_clears
    wait_for = None
    if cheap_quoted and cheap and cheap_quoted not in costs and cheap_quoted in quoted_costs:
        closed_cost = quoted_costs[cheap_quoted]
        open_cost = costs[cheap]
        wait_hurdle = entry_hurdle(obs, settings, feat, None, cheap_quoted)
        if closed_cost > 0 and open_cost / closed_cost - 1.0 > wait_hurdle:
            wait_for = cheap_quoted
            hurdle = wait_hurdle
    shown_gain = best_gain if best_gain is not None else blocked_gain
    if session_blocked and blocked_hurdle is not None:
        hurdle = blocked_hurdle
    fx_blocked = fx_disagrees(obs, settings, cross, facts["bubble_free_pct"])
    depth_blocked = False
    if clears and not depth_ok(obs, best_from, best_to):
        depth_blocked = True
    cost_clears = clears
    if fx_blocked or depth_blocked:
        clears = False
        session_blocked = False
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
        "move_from": best_from if clears or depth_blocked else (blocked_from if session_blocked else None),
        "move_to": best_to if clears or depth_blocked else (blocked_to if session_blocked else None),
        "gain_pct": None if shown_gain is None else shown_gain * 100.0,
        "hurdle_bps": hurdle * 10000.0,
        "hold_margin_bps": hold_margin * 10000.0,
        "clears": clears,
        "fx_blocked": fx_blocked,
        "depth_blocked": depth_blocked,
        "raw_clears": cost_clears and not fx_blocked and not depth_blocked,
        "raw_from": best_from,
        "raw_to": best_to,
    }


def _window(obs: Observation, history: list[Observation] | None, bars: int) -> list[Observation]:
    rows = list(history or [])
    if not rows or rows[-1].ts != obs.ts or rows[-1].gold_18k != obs.gold_18k:
        rows.append(obs)
    if bars <= 1:
        return rows[-1:]
    return rows[-bars:]


def _confirmed(obs: Observation, portfolio: Portfolio, settings: Settings, history: list[Observation] | None, plan: dict) -> bool:
    bars = int(settings.strategy.get("confirm_bars") or 1)
    if bars <= 1:
        return True
    window = _window(obs, history, bars)
    if len(window) < bars:
        return False
    held = plan["held"]
    if held:
        if not plan["raw_clears"] or not plan["raw_to"]:
            return False
        target = plan["raw_to"]
        source = plan["raw_from"]
        for item in window:
            prior = _raw_assess(item, portfolio, settings, None)
            if not prior["raw_clears"] or prior["raw_to"] != target or prior["raw_from"] != source:
                return False
        return True
    if plan.get("wait_for") or plan["cheap"] is None:
        return True
    target = plan["cheap"]
    for item in window:
        prior = _raw_assess(item, portfolio, settings, None)
        if prior.get("wait_for") or prior["cheap"] != target:
            return False
    return True


def assess(
    obs: Observation,
    portfolio: Portfolio,
    settings: Settings,
    feat: Features | None = None,
    history: list[Observation] | None = None,
) -> dict:
    """Executable gold-weight plan, plus the international gap even when Tehran is shut."""
    plan = _raw_assess(obs, portfolio, settings, feat)
    confirmed = _confirmed(obs, portfolio, settings, history, plan)
    plan["confirmed"] = confirmed
    awaiting = (not confirmed) and (
        bool(plan.get("raw_clears"))
        or (not plan["held"] and plan.get("cheap") is not None and not plan.get("wait_for"))
    )
    plan["awaiting_confirmation"] = awaiting
    if not confirmed:
        plan["clears"] = False
        if plan["held"]:
            plan["move_from"] = None
            plan["move_to"] = None
    for key in ("raw_clears", "raw_from", "raw_to"):
        plan.pop(key, None)
    return plan
