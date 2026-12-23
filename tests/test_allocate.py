from datetime import datetime, timezone

from goldarb.models import Features, Leg, Observation, Portfolio, Signal
from goldarb.parsers.tabangohar import parse_tabangohar_html, parse_tabangohar_live
from goldarb.strategy.allocate import allocate

ASOF = datetime(2026, 12, 4, tzinfo=timezone.utc)


def _obs(**overrides) -> Observation:
    base = dict(
        ts=ASOF,
        gold_18k=26_000_000,
        gold_18k_bid=25_900_000,
        gold_18k_ask=26_100_000,
        usd_free=294_000,
        usdt=300_000,
        xau_usd=3700,
        paxg_toman=1_130_000_000,
        paxg_bid=1_128_000_000,
        paxg_ask=1_132_000_000,
        paxg_usdt=3710,
        in_tehran_hours=True,
        quality={"gold_18k": "good", "xau_usd": "good", "paxg_toman": "good", "usd_free": "good", "usdt": "good"},
    )
    base.update(overrides)
    return Observation(**base)


def _feat(**overrides) -> Features:
    base = dict(ready=True, ewma_vol=0.01, usdt_gap_pct=2.0, fair_18k_free=25_800_000, z=-0.2)
    base.update(overrides)
    return Features(**base)


def test_tabangohar_reads_the_live_field_and_ignores_the_short_html_print():
    live = parse_tabangohar_live({"c": "26243000"}, ASOF)
    assert live is not None
    assert live.last == 26_243_000
    assert live.currency == "TOMAN"
    assert live.instrument == "gold_18k"
    short = '<div id="gram18_price_now">26,659 تومان</div>'
    assert parse_tabangohar_html(short, ASOF) is None
    full = '<div id="gram18_price_now">26,243,000 تومان</div>'
    quoted = parse_tabangohar_html(full, ASOF)
    assert quoted is not None and quoted.last == 26_243_000


def test_warmup_keeps_the_whole_cash_book_in_reserve(settings):
    rows = allocate(_obs(), _feat(ready=False), Portfolio(cash_toman=1_000_000), Signal("WAIT", (), 0, 0, ()), settings)
    assert abs(sum(row["weight"] for row in rows) - 1) < 1e-9
    assert abs(sum(row["amount_toman"] for row in rows) - 1_000_000) < 0.05
    reserve = next(row for row in rows if row["bucket"] == "reserve")
    assert reserve["weight"] == 1
    assert reserve["action"] == "wait"
    assert next(row for row in rows if row["bucket"] == "irt")["action"] == "wait"


def test_a_warmup_buy_still_moves_cash_into_gold(settings):
    buy = Signal("BUY", (Leg("buy", "paxg", 1.0),), 0.4, 10, ("deploy",))
    rows = {row["bucket"]: row for row in allocate(_obs(), _feat(ready=False), Portfolio(cash_toman=1_000_000), buy, settings)}
    assert rows["intl"]["action"] == "buy"
    assert rows["intl"]["amount_toman"] > 0
    assert rows["reserve"]["amount_toman"] < 1_000_000


def test_buy_and_a_cheap_usdt_move_different_shares(settings):
    calm = _feat(ewma_vol=0.005, usdt_gap_pct=2.0)
    buy = Signal("BUY", (Leg("buy", "gold_18k", 0.4),), 0.6, 20, ("deploy",))
    bought = {row["bucket"]: row for row in allocate(_obs(), calm, Portfolio(cash_toman=1_000_000), buy, settings)}
    assert bought["gold_18k"]["action"] == "buy"
    assert bought["gold_18k"]["amount_toman"] == 400_000
    assert bought["irt"]["action"] == "sell"
    assert bought["usdt"]["amount_toman"] == 0
    cheap = _feat(ewma_vol=0.005, usdt_gap_pct=-3.0)
    parked = {row["bucket"]: row for row in allocate(_obs(), cheap, Portfolio(cash_toman=1_000_000), Signal("HOLD", (), 0, 0, ()), settings)}
    assert parked["usdt"]["amount_toman"] > 0
    assert parked["usdt"]["action"] == "buy"
    noisy = _feat(ewma_vol=0.08, usdt_gap_pct=2.0)
    quiet = {row["bucket"]: row["amount_toman"] for row in allocate(_obs(), calm, Portfolio(cash_toman=1_000_000), Signal("HOLD", (), 0, 0, ()), settings)}
    loud = {row["bucket"]: row["amount_toman"] for row in allocate(_obs(), noisy, Portfolio(cash_toman=1_000_000), Signal("HOLD", (), 0, 0, ()), settings)}
    assert loud["reserve"] > quiet["reserve"]
    assert abs(sum(loud.values()) - 1_000_000) < 0.05
