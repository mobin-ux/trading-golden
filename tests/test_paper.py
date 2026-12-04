from dataclasses import replace
from datetime import datetime, timezone

from goldarb.execution.paper import execute, walk_vwap
from goldarb.models import BookLevel, Leg, Portfolio, Signal
from goldarb.strategy.decide import decide
from goldarb.analytics.features import features_at
from goldarb.observe import bar_observation
from tests.test_backtest import _bar


def test_walk_vwap_stops_at_the_requested_quantity():
    levels = (BookLevel(100, 1), BookLevel(110, 1))
    price, filled = walk_vwap(levels, 1.5)
    assert filled == 1.5
    assert price == (100 + 55) / 1.5


def test_exchange_minimum_blocks_a_dust_buy(settings):
    costs = dict(settings.costs)
    costs["enforce_exchange_minimums"] = True
    costs["exchange_min_gram_18k"] = 1.0
    strict = replace(settings, costs=costs)
    obs = bar_observation(_bar(datetime(2026, 1, 3, 12, tzinfo=timezone.utc), gold=26_000_000), strict)
    portfolio = Portfolio(cash_toman=1_000_000)
    signal = Signal("BUY", (Leg("buy", "gold_18k", 1.0),), 1, 0, ("try",), obs.ts)
    fills = execute(portfolio, signal, obs, strict)
    assert fills == []
    assert portfolio.grams_18k == 0


def test_kill_switch_latches_after_a_gram_drawdown(settings):
    now = datetime(2026, 1, 3, 12, tzinfo=timezone.utc)
    obs = bar_observation(_bar(now, gold=26_000_000, paxg=1_100_000_000), settings)
    portfolio = Portfolio(cash_toman=0, grams_18k=1.2, peak_pure_grams=1.0)
    signal = Signal("SELL", (Leg("sell", "gold_18k", 0.2),), 1, 0, ("cut",), now)
    fills = execute(portfolio, signal, obs, settings)
    assert fills
    assert portfolio.killed
    feat = features_at([obs], {**settings.strategy, "min_history": 1})
    follow = decide(feat, obs, portfolio, settings, 1)
    assert follow.action == "SELL"
    assert any("kill switch" in reason for reason in follow.reasons)
