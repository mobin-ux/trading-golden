import random
from dataclasses import replace
from datetime import datetime
from zoneinfo import ZoneInfo

from goldarb.analytics.features import feature_frame
from goldarb.backtest.engine import run_backtest
from goldarb.backtest.metrics import deflated_sharpe, sharpe_ratio
from goldarb.backtest.synthetic import SYNTHETIC_BANNER, generate_synthetic
from goldarb.backtest.walkforward import walk_forward
from goldarb.constants import PURITY_18K
from goldarb.observe import Bar, bar_observation
from goldarb.report_html import render_report
from goldarb.session import persist_backtest
from goldarb.storage.sqlite_repo import Repository

TEHRAN = ZoneInfo("Asia/Tehran")


def _bar(ts: datetime, gold: float = 26_000_000, paxg: float = 1_130_000_000, usd: float = 300_000, xau: float = 3700) -> Bar:
    if ts.tzinfo is None:
        ts = ts.replace(tzinfo=TEHRAN)
    return Bar(
        ts=ts,
        gold_18k=gold,
        usd_free=usd,
        usdt=usd * 1.02,
        xau_usd=xau,
        paxg_toman=paxg,
        xaut_toman=paxg * 1.001,
        emami=gold / PURITY_18K * 7.3197 * 1.02,
        mesghal=gold * 4.3318,
        paxg_usdt=xau * 1.004,
        synthetic=True,
        bar_seconds=86400,
        origin="synthetic",
    )


def _fast(settings):
    strategy = dict(settings.strategy)
    strategy["min_history"] = 1
    strategy["entry_z"] = 99
    return replace(settings, strategy=strategy)


def test_future_data_does_not_change_past_decisions(settings):
    bars = generate_synthetic(160, seed=11)
    # A latched kill switch would hide a later price change. This test is about causality.
    loose = replace(settings, strategy={**settings.strategy, "max_gram_drawdown": 0.99})
    original = run_backtest(bars, loose)
    cut = 90
    mutated = []
    for i, bar in enumerate(bars):
        if i < cut:
            mutated.append(bar)
        else:
            mutated.append(replace(bar, gold_18k=bar.gold_18k * 0.72, paxg_toman=bar.paxg_toman * 1.35))
    changed = run_backtest(mutated, loose)
    assert [(item.action, item.reasons) for item in original.signals[:cut]] == [
        (item.action, item.reasons) for item in changed.signals[:cut]
    ]
    assert any(
        original.signals[i].action != changed.signals[i].action or original.signals[i].reasons != changed.signals[i].reasons
        for i in range(cut, len(original.signals))
    )
    prefix = feature_frame([bar_observation(bar, settings) for bar in bars[:cut]], settings.strategy)
    full = feature_frame([bar_observation(bar, settings) for bar in bars], settings.strategy)
    assert [row.x for row in prefix] == [row.x for row in full[:cut]]
    assert [row.z for row in prefix] == [row.z for row in full[:cut]]


def test_fill_uses_the_next_bar(settings):
    fast = _fast(settings)
    first = _bar(datetime(2026, 1, 3, 12, tzinfo=TEHRAN), gold=26_000_000, paxg=1_200_000_000)
    confirm = _bar(datetime(2026, 1, 4, 12, tzinfo=TEHRAN), gold=26_000_000, paxg=1_200_000_000)
    arrival_bar = _bar(datetime(2026, 1, 5, 12, tzinfo=TEHRAN), gold=20_000_000, paxg=900_000_000)
    result = run_backtest([first, confirm, arrival_bar], fast)
    assert result.signals[0].action == "WAIT"
    assert result.signals[1].action == "BUY"
    assert "not a risk-free gap" in " ".join(result.signals[1].reasons)
    assert result.fills
    fill = result.fills[0]
    assert fill.ts == arrival_bar.ts
    arrival = bar_observation(arrival_bar, fast)
    expected = {"gold_18k": arrival.gold_18k_ask, "paxg": arrival.paxg_ask, "xaut": arrival.xaut_ask}[fill.instrument]
    assert fill.price == expected
    signal_bar = bar_observation(confirm, fast)
    signal_ask = {"gold_18k": signal_bar.gold_18k_ask, "paxg": signal_bar.paxg_ask, "xaut": signal_bar.xaut_ask}[fill.instrument]
    assert fill.price != signal_ask


def test_walk_forward_reports_only_the_test_window(settings):
    bars = generate_synthetic(180, seed=5)
    report = walk_forward(bars, settings, train=80, test=30)
    assert report.folds
    assert report.trials == 3
    for fold in report.folds:
        assert len(fold.result.bars) == 30
        assert fold.result.bars[0].ts == bars[fold.test_start].ts
        assert fold.result.bars[-1].ts == bars[fold.test_end - 1].ts
        assert all(bar.ts >= bars[fold.test_start].ts for bar in fold.result.bars)


def test_more_trials_deflate_a_positive_sharpe():
    rng = random.Random(1)
    returns = [rng.gauss(0.002, 0.02) for _ in range(120)]
    assert sharpe_ratio(returns) > 0
    single = deflated_sharpe(returns, 1)
    many = deflated_sharpe(returns, 40)
    assert single is not None and many is not None
    assert many < single


def test_synthetic_report_is_labelled(settings, tmp_path):
    bars = generate_synthetic(40, seed=2)
    result = run_backtest(bars, settings)
    assert result.origin == "synthetic"
    assert SYNTHETIC_BANNER.startswith("SYNTHETIC")
    path = tmp_path / "report.html"
    render_report(result, {}, trials=1, path=path, title="goldarb")
    text = path.read_text(encoding="utf-8")
    assert "نمونه هستند" in text
    assert 'dir="rtl"' in text
    assert "https://" not in text and "http://" not in text
    assert "<svg" in text


def test_repository_round_trip(settings, tmp_path):
    bars = generate_synthetic(40, seed=4)
    result = run_backtest(bars, settings)
    repo = Repository(tmp_path / "goldarb.sqlite")
    persist_backtest(repo, result, settings)
    ticks = repo.ticks(10)
    assert ticks
    assert ticks[-1]["origin"] == "synthetic"
    assert "grams_18k" in ticks[-1] and "paxg_oz" in ticks[-1]
    assert len(result.positions) == len(result.pure_grams)
    assert repo.signals(5)
    mode = repo._connect().execute("PRAGMA journal_mode").fetchone()[0]
    assert mode.lower() == "wal"
