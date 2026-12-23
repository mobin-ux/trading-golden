"""The book moves only when the round trip adds pure gold after costs."""

from datetime import datetime, timezone

from goldarb.execution.paper import execute
from goldarb.models import Features, Observation, Portfolio
from goldarb.strategy.arbitrage import assess, gram_gain
from goldarb.strategy.decide import decide, stake_fraction

ASOF = datetime(2026, 6, 6, 12, tzinfo=timezone.utc)
QUALITY = {"gold_18k": "good", "paxg_toman": "good", "xaut_toman": "bad", "xau_usd": "good", "usd_free": "good", "usdt": "good"}


def _obs(**overrides) -> Observation:
    base = dict(
        ts=ASOF,
        gold_18k=40_000_000,
        gold_18k_bid=39_800_000,
        gold_18k_ask=40_200_000,
        usd_free=300_000,
        usdt=305_000,
        xau_usd=3900,
        paxg_toman=900_000_000,
        paxg_bid=898_000_000,
        paxg_ask=902_000_000,
        paxg_usdt=3900,
        in_tehran_hours=True,
        quality=QUALITY,
    )
    base.update(overrides)
    return Observation(**base)


def _ready(z: float = 0.0) -> Features:
    return Features(ready=True, z=z, theta=0.0, phi=0.9, half_life=8, sigma=0.01, x=0.0)


def test_a_rich_tehran_book_sells_into_the_cheaper_token_even_when_z_is_flat(settings):
    obs = _obs()
    held = Portfolio(cash_toman=0, grams_18k=2)
    plan = assess(obs, held, settings)
    assert plan["cross_pct"] > 0
    assert plan["clears"]
    assert plan["move_from"] == "gold_18k"
    assert plan["move_to"] == "paxg"
    assert plan["gain_pct"] > float(settings.strategy["margin_bps"]) / 100
    signal = decide(_ready(0.0), obs, held, settings, 40)
    assert signal.action == "SELL"
    assert [leg.instrument for leg in signal.legs] == ["gold_18k", "paxg"]
    assert all(leg.fraction == 1.0 for leg in signal.legs)
    assert any("gold weight" in reason for reason in signal.reasons)
    before = held.pure_grams()
    fills = execute(held, signal, obs, settings)
    assert len(fills) == 2
    assert held.pure_grams() > before


def test_a_gap_inside_costs_keeps_the_gold_already_held(settings):
    pure = 900_000_000 / 31.1034768
    gold = pure * 0.75
    obs = _obs(
        gold_18k=gold,
        gold_18k_bid=gold * 0.999,
        gold_18k_ask=gold * 1.001,
        paxg_bid=900_000_000 * 0.999,
        paxg_ask=900_000_000 * 1.001,
    )
    held = Portfolio(cash_toman=0, grams_18k=1)
    gain = gram_gain(obs, "gold_18k", "paxg", settings)
    assert gain is not None and gain <= float(settings.strategy["margin_bps"]) / 10000
    signal = decide(_ready(3.0), obs, held, settings, 40)
    assert signal.action == "HOLD"
    assert signal.legs == ()
    assert any("does not add gold weight" in reason for reason in signal.reasons)


def test_flat_cash_buys_the_cheaper_gold_instead_of_waiting_in_toman(settings):
    obs = _obs()
    flat = Portfolio(cash_toman=1_000_000)
    plan = assess(obs, flat, settings)
    assert plan["cheap"] == "paxg"
    signal = decide(_ready(-2.0), obs, flat, settings, 40)
    assert signal.action == "BUY"
    assert signal.legs == tuple(signal.legs)
    assert len(signal.legs) == 1
    assert signal.legs[0].side == "buy"
    assert signal.legs[0].instrument == "paxg"
    assert signal.legs[0].fraction == 1.0
    assert any("cash does not add gold weight" in reason for reason in signal.reasons)


def test_stake_grows_with_the_gap_and_a_wide_one_uses_the_whole_book(settings):
    margin = float(settings.strategy["margin_bps"]) / 10000
    assert stake_fraction(margin * 2, settings) < 1
    assert stake_fraction(margin * 8, settings) == 1.0


def test_a_wide_gap_trades_before_the_spread_model_is_ready(settings):
    signal = decide(Features(ready=False), _obs(), Portfolio(cash_toman=1_000_000), settings, 3)
    assert signal.action == "BUY"
    assert signal.legs[0].instrument == "paxg"
    assert signal.legs[0].fraction == 1.0


def test_a_flat_book_buys_gold_during_warmup_even_when_the_gap_is_small(settings):
    pure = 900_000_000 / 31.1034768
    gold = pure * 0.75
    obs = _obs(
        gold_18k=gold,
        gold_18k_bid=gold * 0.999,
        gold_18k_ask=gold * 1.001,
        paxg_bid=900_000_000 * 0.999,
        paxg_ask=900_000_000 * 1.001,
    )
    signal = decide(
        Features(ready=False, notes=("warming up (1/30)",)),
        obs,
        Portfolio(cash_toman=100_000_000),
        settings,
        1,
    )
    assert signal.action == "BUY"
    assert signal.legs[0].fraction == 1.0
    assert signal.legs[0].instrument in {"gold_18k", "paxg"}


def test_a_closed_tehran_session_does_not_sell_the_domestic_grams(settings):
    obs = _obs(in_tehran_hours=False)
    held = Portfolio(cash_toman=0, grams_18k=2)
    signal = decide(_ready(0.0), obs, held, settings, 40)
    assert signal.action == "HOLD"
    assert signal.legs == ()
    assert any("session is closed" in reason for reason in signal.reasons)
