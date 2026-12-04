"""Walk-forward selection. Only the test window is reported."""

from __future__ import annotations

from dataclasses import dataclass, replace

from goldarb.backtest.engine import BacktestResult, run_backtest, run_benchmark
from goldarb.backtest.metrics import deflated_sharpe, log_returns, sharpe_ratio
from goldarb.config import Settings
from goldarb.observe import Bar


@dataclass
class Fold:
    train_start: int
    test_start: int
    test_end: int
    params: dict[str, float]
    result: BacktestResult
    domestic_grams: float
    paxg_grams: float


@dataclass
class WalkForward:
    folds: list[Fold]
    trials: int
    oos_returns: list[float]
    sharpe: float | None
    deflated: float | None


def _with(settings: Settings, params: dict) -> Settings:
    strategy = dict(settings.strategy)
    strategy.update(params)
    return replace(settings, strategy=strategy)


def default_grid(settings: Settings) -> list[dict[str, float]]:
    base_window = int(settings.strategy["ou_window"])
    return [
        {"entry_z": 1.0, "margin_bps": 10, "ou_window": max(20, base_window - 10)},
        {"entry_z": float(settings.strategy["entry_z"]), "margin_bps": float(settings.strategy["margin_bps"]), "ou_window": base_window},
        {"entry_z": 1.75, "margin_bps": 30, "ou_window": base_window},
    ]


def walk_forward(
    bars: list[Bar],
    settings: Settings,
    *,
    train: int = 120,
    test: int = 40,
    grid: list[dict[str, float]] | None = None,
) -> WalkForward:
    grid = grid or default_grid(settings)
    folds: list[Fold] = []
    start = 0
    while start + train + test <= len(bars):
        test_start = start + train
        test_end = test_start + test
        best_params = grid[0]
        best_grams = -1.0
        for params in grid:
            trained = run_backtest(bars[start:test_start], _with(settings, params))
            if trained.portfolio.pure_grams() > best_grams:
                best_grams = trained.portfolio.pure_grams()
                best_params = params
        chosen = _with(settings, best_params)
        # Features may look at the train tail. The book and the pending order reset at the test boundary.
        full = run_backtest(bars[start:test_end], chosen, reset_index=train, record_from=train)
        domestic = run_benchmark(bars[start:test_end], settings, "gold_18k", record_from=train)
        paxg = run_benchmark(bars[start:test_end], settings, "paxg", record_from=train)
        folds.append(
            Fold(
                train_start=start,
                test_start=test_start,
                test_end=test_end,
                params=dict(best_params),
                result=full,
                domestic_grams=domestic.portfolio.pure_grams(),
                paxg_grams=paxg.portfolio.pure_grams(),
            )
        )
        start += test
    returns: list[float] = []
    for fold in folds:
        returns.extend(log_returns(fold.result.gram_wealth_path))
    return WalkForward(
        folds=folds,
        trials=len(grid),
        oos_returns=returns,
        sharpe=sharpe_ratio(returns),
        deflated=deflated_sharpe(returns, len(grid)),
    )
