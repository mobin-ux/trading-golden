from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from goldarb.clock import in_tehran_session
from goldarb.market.aggregate import mad_mask, screen_quotes
from goldarb.market.book import MarketBook
from goldarb.models import RawQuote
from goldarb.units import eighteen_k_from_mesghal


def test_tehran_session_is_saturday_to_wednesday():
    # 2026-01-03 is a Saturday. Thursday and Friday are the weekend.
    assert in_tehran_session(_tehran(2026, 1, 3, 11, 0))
    assert in_tehran_session(_tehran(2026, 1, 3, 12, 0))
    assert not in_tehran_session(_tehran(2026, 1, 3, 10, 59))
    assert not in_tehran_session(_tehran(2026, 1, 3, 18, 0))
    assert not in_tehran_session(_tehran(2026, 1, 1, 12, 0))  # Thursday
    assert not in_tehran_session(_tehran(2026, 1, 2, 12, 0))  # Friday


def _tehran(year, month, day, hour, minute=0):
    return datetime(year, month, day, hour, minute, tzinfo=ZoneInfo("Asia/Tehran"))


def test_mad_rejects_an_outlier_and_keeps_a_zero_mad_cluster():
    assert mad_mask([10, 10, 10, 100], 3.5) == [True, True, True, False]
    assert mad_mask([10, 10, 10, 10], 3.5) == [True, True, True, True]


def test_jump_and_crossed_quotes_are_dropped(settings):
    now = datetime(2026, 12, 4, 12, tzinfo=timezone.utc)
    rule = settings.rules["gold_18k"]
    crossed = RawQuote("gold_18k", "tgju", "TOMAN", now, bid=30_000_000, ask=20_000_000, last=25_000_000)
    sane = RawQuote("gold_18k", "brsapi", "TOMAN", now, last=26_000_000)
    kept, _notes = screen_quotes([crossed, sane], rule=rule, asof=now, previous=26_000_000, mad_z=3.5)
    assert kept == [sane]
    jumped = RawQuote("gold_18k", "tgju", "TOMAN", now, last=40_000_000)
    kept, notes = screen_quotes([jumped], rule=rule, asof=now, previous=26_000_000, mad_z=3.5)
    assert kept == []
    assert any("jump" in note for note in notes)
    stale = RawQuote("gold_18k", "tgju", "TOMAN", now - timedelta(days=5), last=26_000_000)
    kept, notes = screen_quotes([stale], rule=rule, asof=now, previous=None, mad_z=3.5)
    assert kept == []
    assert any("stale" in note for note in notes)


def test_paxg_is_not_used_as_the_spot_price(settings):
    now = datetime(2026, 12, 4, 12, tzinfo=timezone.utc)
    token = RawQuote("paxg_usdt", "binance", "USD", now, bid=3700, ask=3702, last=3701, basis="paxg_proxy")
    state = MarketBook(settings).build([token], now)["xau_usd"]
    assert state.mid is None
    assert state.quality == "bad"


def test_spot_sources_agree_and_a_futures_print_stays_out(settings):
    now = datetime(2026, 12, 4, 12, tzinfo=timezone.utc)
    primary = RawQuote("xau_usd", "swissquote", "USD", now, bid=3786, ask=3787)
    second = RawQuote("xau_usd", "goldspot", "USD", now, last=3787.2)
    futures = RawQuote("xau_usd", "yahoo", "USD", now, last=3900, basis="futures")
    wild = RawQuote("xau_usd", "goldapi", "USD", now, last=5000)
    state = MarketBook(settings).build([primary, second, futures, wild], now)["xau_usd"]
    assert state.basis is None
    assert state.mid is not None and 3786 < state.mid < 3788
    assert "yahoo" not in state.sources
    assert "goldapi" not in state.sources
    assert "swissquote" in state.sources and "goldspot" in state.sources


def test_tgju_ounce_is_spot_and_futures_stay_out(settings):
    now = datetime(2026, 12, 7, 1, 20, tzinfo=timezone.utc)
    ounce = RawQuote("xau_usd", "tgju", "USD", now, last=3781.62)
    futures = RawQuote("xau_usd", "yahoo", "USD", now, last=3900, basis="futures")
    state = MarketBook(settings).build([ounce, futures], now)["xau_usd"]
    assert state.basis is None
    assert state.mid == 3781.62
    assert "tgju" in state.sources
    assert "yahoo" not in state.sources


def test_futures_is_only_a_labelled_fallback(settings):
    now = datetime(2026, 12, 4, 12, tzinfo=timezone.utc)
    futures = RawQuote("xau_usd", "yahoo", "USD", now, last=3900, basis="futures")
    state = MarketBook(settings).build([futures], now)["xau_usd"]
    assert state.mid == 3900
    assert state.basis == "futures"
    assert state.quality == "degraded"


def test_missing_18k_falls_back_to_mesghal(settings):
    now = datetime(2026, 12, 4, 12, tzinfo=timezone.utc)
    mesghal = 116_246_000.0
    quote = RawQuote("mesghal", "tgju", "TOMAN", now, last=mesghal)
    state = MarketBook(settings).build([quote], now)["gold_18k"]
    assert state.mid == eighteen_k_from_mesghal(mesghal)
    assert state.basis == "derived_mesghal"
    assert state.quality == "degraded"
