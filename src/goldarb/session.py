"""One market step, shared by the live loop. Fills use this tick; new orders wait for the next one."""

from __future__ import annotations

import logging
from datetime import datetime, timezone

from goldarb.analytics.features import features_at, gram_wealth
from goldarb.config import Settings
from goldarb.execution.paper import execute
from goldarb.market.book import MarketBook
from goldarb.models import Fill, Observation, Portfolio, Signal
from goldarb.observe import bar_observation, observation_from_payload, observation_from_states
from goldarb.providers.hub import ProviderHub
from goldarb.storage.sqlite_repo import Repository
from goldarb.strategy.allocate import allocate
from goldarb.strategy.arbitrage import assess
from goldarb.strategy.decide import decide

log = logging.getLogger("goldarb.session")


def payload_from(obs: Observation, feat, portfolio: Portfolio, signal: Signal, origin: str, settings: Settings | None = None) -> dict:
    upper = None if feat.theta is None or feat.sigma is None else feat.theta + feat.sigma
    lower = None if feat.theta is None or feat.sigma is None else feat.theta - feat.sigma
    price = feat.dom_pure or feat.paxg_pure
    body = {
        "origin": origin,
        "gold_18k": obs.gold_18k,
        "usd_free": obs.usd_free,
        "usdt": obs.usdt,
        "xau_usd": obs.xau_usd,
        "paxg_toman": obs.paxg_toman,
        "paxg_usdt": obs.paxg_usdt,
        "xaut_toman": obs.xaut_toman,
        "emami": obs.emami,
        "fair_free": feat.fair_18k_free,
        "fair_usdt": feat.fair_18k_usdt,
        "x": feat.x,
        "x_mean": feat.theta,
        "x_upper": upper,
        "x_lower": lower,
        "z": feat.z,
        "half_life": feat.half_life,
        "bubble_free_pct": feat.bubble_free_pct,
        "bubble_usdt_pct": feat.bubble_usdt_pct,
        "implied_usd": feat.implied_usd,
        "coin_bubble_pct": feat.coin_bubble_pct,
        "paxg_premium_pct": feat.paxg_premium_pct,
        "usdt_gap_pct": feat.usdt_gap_pct,
        "pure_grams": portfolio.pure_grams(),
        "cash": portfolio.cash_toman,
        "grams_18k": portfolio.grams_18k,
        "paxg_oz": portfolio.paxg_oz,
        "xaut_oz": portfolio.xaut_oz,
        "gram_wealth": gram_wealth(portfolio.cash_toman, portfolio.pure_grams(), price),
        "quality": obs.quality,
        "signal_action": signal.action,
        "edge_bps": signal.expected_edge_bps,
        "confidence": signal.confidence,
        "reasons": list(signal.reasons),
        "killed": portfolio.killed,
        "synthetic": obs.synthetic,
        "in_tehran_hours": obs.in_tehran_hours,
        "basis": obs.basis,
        "xau_source": ", ".join(obs.xau_sources),
        "xau_quote_ts": None if obs.xau_quote_ts is None else obs.xau_quote_ts.isoformat(),
        "xau_freshness": _freshness(obs, settings),
        "ewma_vol": feat.ewma_vol,
        "variance_ratio": feat.variance_ratio,
        "lead_lag_beta": feat.lead_lag_beta,
        "corr": feat.corr,
    }
    if settings is not None:
        body["allocation"] = allocate(obs, feat, portfolio, signal, settings)
        body["arb"] = assess(obs, portfolio, settings)
    return body


def _freshness(obs: Observation, settings: Settings | None) -> str:
    if obs.xau_usd is None or obs.xau_quote_ts is None:
        return "missing"
    if settings is None:
        return "fresh"
    age = (obs.ts - obs.xau_quote_ts).total_seconds()
    rule = settings.rules["xau_usd"]
    if age > rule.stale_seconds:
        return "stale"
    if age > rule.warn_seconds:
        return "delayed"
    return "fresh"


class Session:
    def __init__(self, settings: Settings, repo: Repository) -> None:
        self.settings = settings
        self.repo = repo
        self.hub = ProviderHub(settings)
        self.book = MarketBook(settings)
        self.portfolio = Portfolio(cash_toman=float(settings.cash_toman))
        self.history: list[Observation] = []
        self.pending: Signal | None = None
        self.index = 0
        self._restore()

    def _cap(self) -> int:
        window = max(int(self.settings.strategy["ou_window"]), int(self.settings.strategy["min_history"]))
        return max(120, min(400, window * 4))

    def _remember(self, obs: Observation) -> None:
        self.history.append(obs)
        cap = self._cap()
        if len(self.history) > cap:
            self.history = self.history[-cap:]

    def _restore(self) -> None:
        rows = self.repo.ticks(self._cap())
        self.history = [observation_from_payload(row) for row in rows]
        self.index = self.repo.count_ticks()
        if not rows:
            return
        last = rows[-1]
        cash = last.get("cash")
        self.portfolio = Portfolio(
            cash_toman=float(self.settings.cash_toman if cash is None else cash),
            grams_18k=float(last.get("grams_18k") or 0),
            paxg_oz=float(last.get("paxg_oz") or 0),
            xaut_oz=float(last.get("xaut_oz") or 0),
            killed=bool(last.get("killed")),
        )
        self.portfolio.peak_pure_grams = self.portfolio.pure_grams()

    async def fetch_once(self) -> dict:
        quotes, health = await self.hub.fetch_all()
        for status in health.values():
            self.repo.save_provider(status)
        asof = datetime.now(timezone.utc)
        states = self.book.build(quotes, asof)
        obs = observation_from_states(states, asof, self.settings)
        self._remember(obs)
        feat = features_at(self.history, self.settings.strategy)
        signal = decide(feat, obs, self.portfolio, self.settings, self.index)
        self.repo.save_tick(asof, "live", payload_from(obs, feat, self.portfolio, signal, "live", self.settings))
        self.repo.save_signal(signal)
        self.repo.maybe_backup()
        self.index += 1
        return {"observation": obs, "features": feat, "signal": signal, "health": health, "states": states}

    async def step(self) -> dict:
        quotes, health = await self.hub.fetch_all()
        for status in health.values():
            self.repo.save_provider(status)
        asof = datetime.now(timezone.utc)
        states = self.book.build(quotes, asof)
        obs = observation_from_states(states, asof, self.settings)
        fills: list[Fill] = []
        if self.pending is not None:
            fills = execute(self.portfolio, self.pending, obs, self.settings)
            if fills:
                self.portfolio.cooldown_until = self.index + int(self.settings.strategy["cooldown_bars"])
            self.pending = None
            for fill in fills:
                self.repo.save_trade(fill)
        self._remember(obs)
        feat = features_at(self.history, self.settings.strategy)
        signal = decide(feat, obs, self.portfolio, self.settings, self.index)
        if signal.action in {"BUY", "SELL"} and signal.legs:
            self.pending = signal
        self.repo.save_tick(asof, "live", payload_from(obs, feat, self.portfolio, signal, "live", self.settings))
        self.repo.save_signal(signal)
        self.repo.maybe_backup()
        self.index += 1
        log.info(
            "tick",
            extra={
                "data": {
                    "action": signal.action,
                    "edge_bps": round(signal.expected_edge_bps, 2),
                    "pure_grams": self.portfolio.pure_grams(),
                    "cash": round(self.portfolio.cash_toman, 2),
                }
            },
        )
        return {"signal": signal, "fills": fills, "health": health}


def persist_backtest(repo: Repository, result, settings: Settings) -> None:
    repo.clear()
    origin = result.origin
    for i, bar in enumerate(result.bars):
        obs = bar_observation(bar, settings)
        feat = result.features[i]
        signal = result.signals[i]
        book = Portfolio(cash_toman=result.cash_path[i])
        body = payload_from(obs, feat, book, signal, origin, settings)
        body["pure_grams"] = result.pure_grams[i]
        body["cash"] = result.cash_path[i]
        if i < len(result.positions):
            body.update(result.positions[i])
        body["gram_wealth"] = result.gram_wealth_path[i]
        body["synthetic"] = bool(bar.synthetic)
        repo.save_tick(bar.ts, origin, body)
        repo.save_signal(signal)
    for fill in result.fills:
        repo.save_trade(fill)
