"""The book moves only when the round trip adds pure gold after costs."""

from datetime import datetime, timezone

from goldarb.execution.paper import execute
from goldarb.analytics.features import feature_frame
from goldarb.models import BookLevel, Features, Observation, Portfolio
from goldarb.strategy.arbitrage import assess, entry_hurdle, gram_gain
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


def _seen(obs: Observation) -> list[Observation]:
    return [obs, obs]


def test_a_rich_tehran_book_sells_into_the_cheaper_token_even_when_z_is_flat(settings):
    obs = _obs()
    held = Portfolio(cash_toman=0, grams_18k=2)
    plan = assess(obs, held, settings, history=_seen(obs))
    assert plan["cross_pct"] > 0
    assert plan["clears"]
    assert plan["move_from"] == "gold_18k"
    assert plan["move_to"] == "paxg"
    assert plan["gain_pct"] > float(settings.strategy["margin_bps"]) / 100
    signal = decide(_ready(0.0), obs, held, settings, 40, _seen(obs))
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
    signal = decide(_ready(3.0), obs, held, settings, 40, _seen(obs))
    assert signal.action == "HOLD"
    assert signal.legs == ()
    assert any("does not add gold weight" in reason for reason in signal.reasons)


def test_flat_cash_buys_the_cheaper_gold_instead_of_waiting_in_toman(settings):
    obs = _obs()
    flat = Portfolio(cash_toman=1_000_000)
    plan = assess(obs, flat, settings, history=_seen(obs))
    assert plan["cheap"] == "paxg"
    signal = decide(_ready(-2.0), obs, flat, settings, 40, _seen(obs))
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
    obs = _obs()
    signal = decide(Features(ready=False), obs, Portfolio(cash_toman=1_000_000), settings, 3, _seen(obs))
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
        _seen(obs),
    )
    assert signal.action == "BUY"
    assert signal.legs[0].fraction == 1.0
    assert signal.legs[0].instrument in {"gold_18k", "paxg"}


def test_a_persistent_gap_stays_visible_after_the_short_window_absorbs_it(settings):
    history = []
    for i in range(80):
        wiggle = 20_000_000 + (i % 5) * 8_000
        history.append(
            _cheap_tehran(
                in_tehran_hours=True,
                ts=ASOF.replace(minute=i % 60),
                gold_18k=wiggle,
                gold_18k_bid=wiggle * 0.997,
                gold_18k_ask=wiggle * 1.003,
            )
        )
    strategy = {**settings.strategy, "ou_window": 20, "level_window": 60, "min_history": 10}
    rows = feature_frame(history, strategy)
    last = rows[-1]
    assert last.bubble_free_pct is not None and last.bubble_free_pct < -1
    assert last.z_level is not None
    # The level gap is the international dislocation. The short fit is allowed to settle.
    assert abs(last.bubble_free_pct) > 1


def test_a_closed_tehran_session_does_not_sell_the_domestic_grams(settings):
    obs = _obs(in_tehran_hours=False)
    held = Portfolio(cash_toman=0, grams_18k=2)
    signal = decide(_ready(0.0), obs, held, settings, 40, _seen(obs))
    assert signal.action == "HOLD"
    assert signal.legs == ()
    assert any("session is closed" in reason for reason in signal.reasons)
    plan = assess(obs, held, settings, history=_seen(obs))
    assert plan["held"] == ["gold_18k"]
    assert plan["session_blocked"]
    assert not plan["clears"]


def _cheap_tehran(**overrides) -> Observation:
    # Token pure gram is about 28.9 million toman. 20 million for 18k is cheaper even after the domestic fee.
    values = dict(
        gold_18k=20_000_000,
        gold_18k_bid=19_940_000,
        gold_18k_ask=20_060_000,
        in_tehran_hours=False,
    )
    values.update(overrides)
    return _obs(**values)


def test_closed_cheap_tehran_keeps_the_gold_already_held(settings):
    obs = _cheap_tehran()
    held = Portfolio(cash_toman=0, grams_18k=2)
    plan = assess(obs, held, settings, history=_seen(obs))
    assert plan["cheap_quoted"] == "gold_18k"
    assert plan["held"] == ["gold_18k"]
    assert not plan["clears"]
    signal = decide(_ready(-1.4), obs, held, settings, 40, _seen(obs))
    assert signal.action == "HOLD"
    assert signal.legs == ()
    assert any("already in gold_18k" in reason for reason in signal.reasons)
    assert any("versus spot gold" in reason for reason in signal.reasons)
    assert not any("session is closed" in reason for reason in signal.reasons)


def test_closed_cheap_tehran_does_not_buy_the_richer_token(settings):
    obs = _cheap_tehran()
    flat = Portfolio(cash_toman=1_000_000)
    plan = assess(obs, flat, settings, history=_seen(obs))
    assert plan["wait_for"] == "gold_18k"
    signal = decide(Features(ready=False), obs, flat, settings, 3, _seen(obs))
    assert signal.action == "WAIT"
    assert signal.legs == ()
    assert any("cash waits" in reason for reason in signal.reasons)


def test_the_open_buys_cheap_tehran_before_the_spread_model_is_ready(settings):
    obs = _cheap_tehran(in_tehran_hours=True)
    signal = decide(Features(ready=False), obs, Portfolio(cash_toman=1_000_000), settings, 3, _seen(obs))
    assert signal.action == "BUY"
    assert signal.legs[0].instrument == "gold_18k"
    assert signal.legs[0].fraction == 1.0


def test_the_open_switches_a_token_book_into_cheap_tehran(settings):
    obs = _cheap_tehran(in_tehran_hours=True)
    held = Portfolio(cash_toman=0, paxg_oz=0.05)
    signal = decide(_ready(-2.0), obs, held, settings, 40, _seen(obs))
    assert signal.action == "SELL"
    assert [leg.instrument for leg in signal.legs] == ["paxg", "gold_18k"]
    before = held.pure_grams()
    fills = execute(held, signal, obs, settings)
    assert len(fills) == 2
    assert held.pure_grams() > before


def _band_obs(settings, premium: float) -> Observation:
    pure = 900_000_000 / 31.1034768
    gold = pure * 0.75 * (1 + premium)
    return _obs(
        gold_18k=gold,
        gold_18k_bid=gold * 0.9995,
        gold_18k_ask=gold * 1.0005,
        usd_free=300_000,
        usdt=300_000,
        paxg_bid=900_000_000 * 0.9995,
        paxg_ask=900_000_000 * 1.0005,
    )


def test_a_switch_waits_until_the_edge_clears_the_entry_band(settings):
    held = Portfolio(cash_toman=0, grams_18k=1)
    chosen = None
    for step in range(1, 40):
        obs = _band_obs(settings, step / 1000)
        gain = gram_gain(obs, "gold_18k", "paxg", settings)
        hurdle = entry_hurdle(obs, settings)
        hold = float(settings.strategy["margin_bps"]) / 10000
        if gain is not None and hold < gain <= hurdle:
            chosen = (obs, gain, hurdle)
            break
    assert chosen is not None
    obs, gain, hurdle = chosen
    assert gain > float(settings.strategy["margin_bps"]) / 10000
    signal = decide(_ready(0.0), obs, held, settings, 40, _seen(obs))
    assert signal.action == "HOLD"
    assert signal.legs == ()
    assert any("entry band" in reason for reason in signal.reasons)


def test_a_degraded_quote_raises_the_entry_band(settings):
    clean = _obs(usdt=300_000)
    degraded = _obs(usdt=300_000, quality={**QUALITY, "gold_18k": "degraded"})
    assert entry_hurdle(degraded, settings) > entry_hurdle(clean, settings)


def test_a_wide_usdt_gap_raises_the_entry_band(settings):
    quiet = _obs(usdt=300_000)
    wide = _obs(usdt=306_000)
    assert entry_hurdle(wide, settings) > entry_hurdle(quiet, settings)


def test_a_widening_spread_raises_the_entry_band(settings):
    obs = _obs(usdt=300_000)
    calm = Features(ready=True, z=0.0, x=0.02, momentum_x=0.01, variance_ratio=1.0, usdt_gap_pct=0.0)
    widening = Features(ready=True, z=0.0, x=0.02, momentum_x=0.01, variance_ratio=1.5, usdt_gap_pct=0.0)
    assert entry_hurdle(obs, settings, widening) > entry_hurdle(obs, settings, calm)


def test_a_one_tick_gap_does_not_switch(settings):
    obs = _obs()
    held = Portfolio(cash_toman=0, grams_18k=2)
    signal = decide(_ready(0.0), obs, held, settings, 40, [obs])
    assert signal.action == "HOLD"
    assert signal.legs == ()
    assert any("not confirmed" in reason for reason in signal.reasons)


def test_slippage_is_inside_the_entry_band(settings):
    obs = _obs(usdt=300_000)
    base = float(settings.strategy["entry_margin_bps"]) + float(settings.strategy["slippage_bps"])
    assert entry_hurdle(obs, settings) * 10000 >= base - 1e-6


def test_a_usdt_gap_that_flips_the_spot_sign_blocks_the_switch(settings):
    fair = 3900 * 300_000 / 31.1034768 * 0.75
    gold = fair * 1.03
    token = (gold / 0.75) * 1.08 * 31.1034768
    obs = _obs(
        gold_18k=gold,
        gold_18k_bid=gold * 0.999,
        gold_18k_ask=gold * 1.001,
        usd_free=300_000,
        usdt=309_000,
        xau_usd=3900,
        paxg_toman=token,
        paxg_bid=token * 0.999,
        paxg_ask=token * 1.001,
    )
    held = Portfolio(cash_toman=0, paxg_oz=0.05)
    plan = assess(obs, held, settings, history=_seen(obs))
    assert plan["spot_pct"] is not None and plan["cross_pct"] is not None
    assert plan["spot_pct"] * plan["cross_pct"] < 0
    assert plan["fx_blocked"]
    assert not plan["clears"]
    signal = decide(_ready(0.0), obs, held, settings, 40, _seen(obs))
    assert signal.action == "HOLD"
    assert any("USDT is away" in reason for reason in signal.reasons)


def test_an_empty_visible_book_blocks_the_switch(settings):
    obs = _obs(books={"gold_18k": ((BookLevel(39_800_000, 1),), (BookLevel(40_200_000, 1),)), "paxg": ((), ())})
    held = Portfolio(cash_toman=0, grams_18k=2)
    plan = assess(obs, held, settings, history=_seen(obs))
    assert plan["depth_blocked"]
    assert not plan["clears"]
    signal = decide(_ready(0.0), obs, held, settings, 40, _seen(obs))
    assert signal.action == "HOLD"
    assert any("visible book" in reason for reason in signal.reasons)


def test_a_token_book_waits_while_cheap_tehran_is_closed(settings):
    obs = _cheap_tehran()
    held = Portfolio(cash_toman=0, xaut_oz=0.05)
    signal = decide(_ready(-2.0), obs, held, settings, 40, _seen(obs))
    assert signal.action == "HOLD"
    assert signal.legs == ()
    assert any("until the switch can fill" in reason for reason in signal.reasons)
