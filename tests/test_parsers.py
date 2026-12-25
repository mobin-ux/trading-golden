from datetime import datetime, timezone

from goldarb.config import load_settings
from goldarb.parsers.brsapi import parse_brsapi
from goldarb.parsers.navasan import parse_navasan
from goldarb.parsers.nobitex import parse_nobitex_orderbook, parse_nobitex_stats, parse_nobitex_udf
from goldarb.parsers.tgju import parse_tgju, parse_tgju_history
from goldarb.parsers.xau import parse_binance_bookticker, parse_goldapi, parse_goldspot, parse_metalsdev, parse_swissquote, parse_yahoo_chart
from tests.conftest import load_fixture

ASOF = datetime(2026, 12, 4, tzinfo=timezone.utc)


def test_tgju_keeps_a_live_ounce_clock_that_arrived_as_utc(settings):
    fetched = datetime(2026, 12, 25, 2, 5, tzinfo=timezone.utc)
    payload = {
        "current": {
            "ons": {"p": "3638.64", "ts": "2026-12-25 02:09:18"},
            "tgju_gold_irg18": {"p": "249531000", "ts": "2026-12-25 05:35:13"},
            "tgju_gold_irg18_buy": {"p": "247785000", "ts": "2026-12-25 05:35:13"},
            "geram18": {"p": "248874000", "ts": "2026-12-25 05:35:13"},
        }
    }
    quotes = {quote.instrument: quote for quote in parse_tgju(payload, settings.symbols["tgju"], fetched)}
    ounce_age = (fetched - quotes["xau_usd"].ts).total_seconds()
    gold_age = (fetched - quotes["gold_18k"].ts).total_seconds()
    assert quotes["xau_usd"].last == 3638.64
    assert abs(ounce_age) < 600
    assert abs(gold_age) < 600


def test_tgju_converts_rial_and_keeps_ons_in_usd(settings):
    quotes = {quote.instrument: quote for quote in parse_tgju(load_fixture("tgju_ajax.json"), settings.symbols["tgju"], ASOF)}
    assert quotes["gold_18k"].last == 26_837_600
    assert quotes["gold_18k"].bid == 25_556_500
    assert quotes["gold_18k"].ask == 25_731_100
    assert quotes["usd_free"].last == 294_050
    assert quotes["xau_usd"].last == 3738.80
    assert quotes["xau_usd"].currency == "USD"
    assert quotes["emami"].last == 268_985_000


def test_tgju_history_rows():
    rows = parse_tgju_history(load_fixture("tgju_geram18_history.json"))
    assert rows[0]["close"] == 268_376_000
    assert rows[0]["date"] == "2026/12/03"


def test_nobitex_orderbook_is_rial(settings):
    spec = settings.symbols["nobitex_orderbook"]["PAXGIRT"]
    quote = parse_nobitex_orderbook(load_fixture("nobitex_paxgirt.json"), instrument=spec["instrument"], unit=spec["unit"])
    assert quote is not None
    assert quote.currency == "TOMAN"
    assert quote.last == 1_129_676_924
    assert quote.bid == 1_130_927_263
    assert quote.ask == 1_133_333_333
    assert quote.bid <= quote.ask
    assert quote.bids[0].qty == 0.0022


def test_nobitex_stats_and_udf(settings):
    stats = {quote.instrument: quote for quote in parse_nobitex_stats(load_fixture("nobitex_stats_usdt.json"), settings.symbols["nobitex_stats"])}
    assert stats["usdt"].bid == 304_000
    assert stats["usdt"].ask == 305_990
    bars = parse_nobitex_udf(load_fixture("nobitex_udf.json"), unit="toman")
    assert len(bars) == 3
    assert bars[-1]["close"] == 1_103_330_474


def test_nobitex_udf_tolerates_a_short_close_series():
    payload = {"s": "ok", "t": [1, 2], "c": [10], "v": []}
    rows = parse_nobitex_udf(payload, unit="toman")
    assert len(rows) == 1
    assert rows[0]["close"] == 10


def test_brsapi_toman_and_navasan_units(settings):
    quotes = {quote.instrument: quote for quote in parse_brsapi(load_fixture("brsapi.json"), settings.symbols["brsapi"])}
    assert quotes["gold_18k"].last == 26_837_600
    toman = {quote.instrument: quote for quote in parse_navasan(load_fixture("navasan_toman.json"), settings.symbols["navasan"], unit="toman")}
    rial = {quote.instrument: quote for quote in parse_navasan(load_fixture("navasan.json"), settings.symbols["navasan"], unit="rial")}
    assert toman["gold_18k"].last == 26_837_600
    assert rial["gold_18k"].last == 26_837_600


def test_xau_parsers_keep_usd():
    swiss = parse_swissquote(load_fixture("swissquote_xau.json"), profile="prime")
    assert swiss is not None
    assert swiss.bid == 3748.961
    assert swiss.ask == 3749.599
    binance = parse_binance_bookticker(load_fixture("binance_paxgusdt.json"))
    assert binance is not None
    assert binance.instrument == "paxg_usdt"
    assert binance.basis == "paxg_proxy"
    assert binance.bid == 3731.83
    yahoo = parse_yahoo_chart(load_fixture("yahoo_gcf.json"))
    assert yahoo is not None
    assert yahoo.basis == "futures"
    newer = parse_yahoo_chart(
        {
            "chart": {
                "result": [
                    {
                        "meta": {"regularMarketPrice": 3646.7, "regularMarketTime": 1798137897},
                        "timestamp": [1798135200],
                        "indicators": {"quote": [{"close": [3646.7]}]},
                    }
                ]
            }
        }
    )
    assert newer is not None
    assert newer.ts.timestamp() == 1798137897
    gold = parse_goldapi(load_fixture("goldapi.json"))
    metal = parse_metalsdev(load_fixture("metalsdev.json"))
    assert gold is not None and gold.currency == "USD"
    assert metal is not None and metal.currency == "USD"
    spot = parse_goldspot({"symbol": "XAU", "price": 3787.02, "updatedAt": "2026-12-04T20:59:45Z"})
    assert spot is not None
    assert spot.instrument == "xau_usd"
    assert spot.source == "goldspot"
    assert spot.basis is None
    assert spot.last == 3787.02
    assert parse_goldspot({"symbol": "PAXG", "price": 3700}) is None
