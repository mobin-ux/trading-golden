"""Event-driven backtest. Signals at t fill on the book at t+1, using the same features as live."""

from __future__ import annotations

from dataclasses import dataclass, field

from goldarb.analytics.features import feature_frame, gram_wealth
from goldarb.config import Settings
from goldarb.execution.paper import execute
from goldarb.models import Features, Fill, Portfolio, Signal
from goldarb.observe import Bar, bar_observation
from goldarb.strategy.decide import decide


@dataclass
class BacktestResult:
    signals: list[Signal]
    fills: list[Fill]
    pure_grams: list[float]
    cash_path: list[float]
    gram_wealth_path: list[float]
    features: list[Features]
    positions: list[dict]
    portfolio: Portfolio
    origin: str
    bars: list[Bar] = field(default_factory=list)


def _fresh(settings: Settings) -> Portfolio:
    return Portfolio(cash_toman=float(settings.cash_toman))


def run_backtest(bars: list[Bar], settings: Settings, *, reset_index: int | None = None, record_from: int = 0) -> BacktestResult:
    observations = [bar_observation(bar, settings) for bar in bars]
    frame = feature_frame(observations, settings.strategy)
    portfolio = _fresh(settings)
    pending: Signal | None = None
    signals: list[Signal] = []
    fills: list[Fill] = []
    grams: list[float] = []
    cash: list[float] = []
    wealth: list[float] = []
    positions: list[dict] = []
    cooldown = int(settings.strategy["cooldown_bars"])
    for i, obs in enumerate(observations):
        if reset_index is not None and i == reset_index:
            portfolio = _fresh(settings)
            pending = None
        if pending is not None:
            done = execute(portfolio, pending, obs, settings)
            if done:
                portfolio.cooldown_until = i + cooldown
                fills.extend(done)
            pending = None
        signal = decide(frame[i], obs, portfolio, settings, i, observations[: i + 1])
        signals.append(signal)
        if signal.action in {"BUY", "SELL"} and signal.legs:
            pending = signal
        price = frame[i].dom_pure or frame[i].paxg_pure
        grams.append(portfolio.pure_grams())
        cash.append(portfolio.cash_toman)
        wealth.append(gram_wealth(portfolio.cash_toman, portfolio.pure_grams(), price))
        positions.append(
            {"grams_18k": portfolio.grams_18k, "paxg_oz": portfolio.paxg_oz, "xaut_oz": portfolio.xaut_oz}
        )
    start = max(0, record_from)
    return BacktestResult(
        signals=signals[start:],
        fills=[fill for fill in fills if any(bar.ts == fill.ts for bar in bars[start:])],
        pure_grams=grams[start:],
        cash_path=cash[start:],
        gram_wealth_path=wealth[start:],
        features=frame[start:],
        positions=positions[start:],
        portfolio=portfolio,
        origin=bars[0].origin if bars else "history",
        bars=bars[start:],
    )


def run_benchmark(bars: list[Bar], settings: Settings, venue: str, *, record_from: int = 0) -> BacktestResult:
    """Buy the named venue once, on the next bar, then hold. Same fill code as the strategy."""
    observations = [bar_observation(bar, settings) for bar in bars]
    frame = feature_frame(observations, settings.strategy)
    portfolio = _fresh(settings)
    from goldarb.models import Leg

    pending: Signal | None = None
    ordered = False
    signals: list[Signal] = []
    fills: list[Fill] = []
    grams: list[float] = []
    cash: list[float] = []
    wealth: list[float] = []
    positions: list[dict] = []
    fraction = float(settings.strategy["max_venue_weight"])
    for i, obs in enumerate(observations):
        if record_from and i == record_from:
            portfolio = _fresh(settings)
            pending = None
            ordered = False
        if pending is not None:
            fills.extend(execute(portfolio, pending, obs, settings))
            pending = None
        open_venue = venue != "gold_18k" or obs.in_tehran_hours
        if not ordered and open_venue and obs.quality.get("paxg_toman" if venue == "paxg" else venue, "bad") != "bad":
            pending = Signal("BUY", (Leg("buy", venue, fraction),), 1.0, 0.0, (f"buy and hold {venue}",), obs.ts)
            ordered = True
            signals.append(pending)
        else:
            signals.append(Signal("HOLD", (), 0.0, 0.0, ("benchmark hold",), obs.ts))
        price = frame[i].dom_pure or frame[i].paxg_pure
        grams.append(portfolio.pure_grams())
        cash.append(portfolio.cash_toman)
        wealth.append(gram_wealth(portfolio.cash_toman, portfolio.pure_grams(), price))
        positions.append(
            {"grams_18k": portfolio.grams_18k, "paxg_oz": portfolio.paxg_oz, "xaut_oz": portfolio.xaut_oz}
        )
    start = max(0, record_from)
    return BacktestResult(
        signals=signals[start:],
        fills=[fill for fill in fills if any(bar.ts == fill.ts for bar in bars[start:])],
        pure_grams=grams[start:],
        cash_path=cash[start:],
        gram_wealth_path=wealth[start:],
        features=frame[start:],
        positions=positions[start:],
        portfolio=portfolio,
        origin=bars[0].origin if bars else "history",
        bars=bars[start:],
    )
