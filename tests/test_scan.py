"""The market scan ranks the traded venues and only clears a switch that adds grams after costs."""

from datetime import datetime, timezone

from goldarb.analytics.scan import scan
from goldarb.models import BookLevel, Features, Observation, Portfolio
from goldarb.strategy.arbitrage import entry_hurdle
from goldarb.strategy.decide import decide

ASOF = datetime(2026, 6, 6, 12, tzinfo=timezone.utc)
QUALITY = {
    "gold_18k": "good",
    "paxg_toman": "good",
    "xaut_toman": "good",
    "xau_usd": "good",
    "usd_free": "good",
    "usdt": "good",
}
BOOK = ((BookLevel(1, 1),), (BookLevel(1, 1),))


def _obs(**overrides) -> Observation:
    base = dict(
        ts=ASOF,
        gold_18k=40_000_000,
        gold_18k_bid=39_800_000,
        gold_18k_ask=40_200_000,
        usd_free=300_000,
        usdt=300_000,
        xau_usd=3900,
        paxg_toman=900_000_000,
        paxg_bid=898_000_000,
        paxg_ask=902_000_000,
        xaut_toman=910_000_000,
        xaut_bid=908_000_000,
        xaut_ask=912_000_000,
        paxg_usdt=3900,
        in_tehran_hours=True,
        quality=QUALITY,
        books={"gold_18k": BOOK, "paxg": BOOK, "xaut": BOOK},
    )
    base.update(overrides)
    return Observation(**base)


def _ready() -> Features:
    return Features(ready=True, z=0.0, theta=0.0, phi=0.9, half_life=8, sigma=0.01, x=0.0, usdt_gap_pct=0.0)


def test_scan_ranks_the_cheaper_open_venue_first(settings):
    report = scan(_obs(), Portfolio(cash_toman=0, grams_18k=2), settings, _ready(), [_obs(), _obs()])
    assert report["ranked_open"][0] == "paxg"
    assert report["venues"][0]["buy_cost"] is not None
    assert report["criteria"]["domestic_fee_bps"] == float(settings.costs["domestic_fee_bps"])
    assert report["criteria"]["nobitex_fee_bps"] == float(settings.costs["nobitex_fee_bps"])
    assert report["plan"]["clears"]
    assert report["action"] == "switch"
    assert report["best_switch"]["source"] == "gold_18k"
    assert report["best_switch"]["target"] == "paxg"


def test_scan_holds_when_leaving_the_cheaper_gram_loses_weight(settings):
    cheap = 20_000_000
    obs = _obs(
        gold_18k=cheap,
        gold_18k_bid=cheap * 0.997,
        gold_18k_ask=cheap * 1.003,
        in_tehran_hours=False,
    )
    report = scan(obs, Portfolio(cash_toman=0, grams_18k=2), settings, _ready(), [obs, obs])
    held_switch = next(row for row in report["switches"] if row["source"] == "gold_18k" and row["target"] == "paxg")
    assert held_switch["gain_bps"] < 0
    assert not held_switch["clears"]
    assert "session" in held_switch["blockers"]
    assert report["action"] == "hold"
    assert report["best_switch"] is None


def test_a_token_rotation_clears_when_the_other_token_is_cheaper_after_costs(settings):
    obs = _obs(
        paxg_toman=860_000_000,
        paxg_bid=859_000_000,
        paxg_ask=861_000_000,
        xaut_toman=940_000_000,
        xaut_bid=939_000_000,
        xaut_ask=941_000_000,
        in_tehran_hours=False,
    )
    held = Portfolio(cash_toman=0, xaut_oz=0.05)
    report = scan(obs, held, settings, _ready(), [obs, obs])
    assert report["plan"]["clears"]
    assert report["plan"]["move_from"] == "xaut"
    assert report["plan"]["move_to"] == "paxg"
    signal = decide(_ready(), obs, held, settings, 40, [obs, obs])
    assert signal.action == "SELL"
    assert [leg.instrument for leg in signal.legs] == ["xaut", "paxg"]


def test_a_single_source_token_book_keeps_the_token_hurdle(settings):
    clean = _obs()
    single = _obs(quality={**QUALITY, "paxg_toman": "degraded", "xaut_toman": "degraded"})
    assert entry_hurdle(single, settings, _ready(), "paxg", "xaut") == entry_hurdle(
        clean, settings, _ready(), "paxg", "xaut"
    )


def test_a_degraded_domestic_quote_still_raises_the_switch_hurdle(settings):
    clean = _obs()
    degraded = _obs(quality={**QUALITY, "gold_18k": "degraded"})
    assert entry_hurdle(degraded, settings, _ready(), "gold_18k", "paxg") > entry_hurdle(
        clean, settings, _ready(), "gold_18k", "paxg"
    )


def test_an_empty_domestic_ladder_does_not_block_the_shop_quote(settings):
    obs = _obs(books={"gold_18k": ((), ()), "paxg": BOOK, "xaut": BOOK})
    held = Portfolio(cash_toman=0, grams_18k=2)
    report = scan(obs, held, settings, _ready(), [obs, obs])
    switch = next(row for row in report["switches"] if row["source"] == "gold_18k" and row["target"] == "paxg")
    assert "depth" not in switch["blockers"]
    assert report["plan"]["clears"]


def test_holding_the_cheaper_gram_does_not_claim_confirmation_is_missing(settings):
    cheap = 20_000_000
    obs = _obs(
        gold_18k=cheap,
        gold_18k_bid=cheap * 0.997,
        gold_18k_ask=cheap * 1.003,
        in_tehran_hours=True,
    )
    held = Portfolio(cash_toman=0, grams_18k=2)
    plan = scan(obs, held, settings, _ready(), [obs])["plan"]
    assert plan["cheap_quoted"] == "gold_18k"
    assert not plan["clears"]
    assert plan["awaiting_confirmation"] is False
    signal = decide(_ready(), obs, held, settings, 40, [obs])
    assert signal.action == "HOLD"
    assert not any("not confirmed" in reason for reason in signal.reasons)


def test_decide_records_the_open_venue_ranking(settings):
    obs = _obs()
    signal = decide(_ready(), obs, Portfolio(cash_toman=0, grams_18k=2), settings, 40, [obs, obs])
    assert signal.action == "SELL"
    assert any(reason.startswith("open venues ranked") for reason in signal.reasons)
    assert any(reason.startswith("best switch") for reason in signal.reasons)
