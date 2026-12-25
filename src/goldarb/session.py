"""One market step, shared by the live loop. Fills use this tick; new orders wait for the next one."""

from __future__ import annotations

import logging
from datetime import datetime, timezone

from goldarb.analytics.features import domestic_pure, features_at, gram_wealth, intl_pure
from goldarb.config import Settings
from goldarb.execution.paper import execute
from goldarb.market.book import MarketBook
from goldarb.models import Fill, Leg, Observation, Portfolio, Signal
from goldarb.observe import bar_observation, observation_from_payload, observation_from_states
from goldarb.providers.hub import ProviderHub
from goldarb.storage.sqlite_repo import Repository
from goldarb.analytics.scan import scan
from goldarb.strategy.allocate import allocate
from goldarb.strategy.decide import decide

log = logging.getLogger("goldarb.session")

# The paper book used this starter before the 100,000,000 toman stake.
STARTER_CASH = 1_000_000


def payload_from(
    obs: Observation,
    feat,
    portfolio: Portfolio,
    signal: Signal,
    origin: str,
    settings: Settings | None = None,
    history: list[Observation] | None = None,
) -> dict:
    upper = None if feat.theta is None or feat.sigma is None else feat.theta + feat.sigma
    lower = None if feat.theta is None or feat.sigma is None else feat.theta - feat.sigma
    price = feat.dom_pure or feat.paxg_pure
    body = {
        "origin": origin,
        "gold_18k": obs.gold_18k,
        "gold_18k_bid": obs.gold_18k_bid,
        "gold_18k_ask": obs.gold_18k_ask,
        "usd_free": obs.usd_free,
        "usdt": obs.usdt,
        "xau_usd": obs.xau_usd,
        "paxg_toman": obs.paxg_toman,
        "paxg_bid": obs.paxg_bid,
        "paxg_ask": obs.paxg_ask,
        "paxg_usdt": obs.paxg_usdt,
        "xaut_toman": obs.xaut_toman,
        "xaut_bid": obs.xaut_bid,
        "xaut_ask": obs.xaut_ask,
        "emami": obs.emami,
        "fair_free": feat.fair_18k_free,
        "fair_usdt": feat.fair_18k_usdt,
        "x": feat.x,
        "x_mean": feat.theta,
        "x_upper": upper,
        "x_lower": lower,
        "z": feat.z,
        "z_level": feat.z_level,
        "theta_level": feat.theta_level,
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
        "momentum_x": feat.momentum_x,
        "variance_ratio": feat.variance_ratio,
        "lead_lag_beta": feat.lead_lag_beta,
        "corr": feat.corr,
    }
    if settings is not None:
        body["allocation"] = allocate(obs, feat, portfolio, signal, settings)
        report = scan(obs, portfolio, settings, feat, history)
        body["arb"] = report["plan"]
        body["scan"] = report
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
        self._ensure_stake()
        self._restore_pending()

    def _cap(self) -> int:
        window = max(
            int(self.settings.strategy["ou_window"]),
            int(self.settings.strategy["min_history"]),
            int(self.settings.strategy.get("level_window") or 0),
        )
        return max(180, min(480, window * 3))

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

    def _ensure_stake(self) -> None:
        """Place the paper stake until its gold weight is recorded. A later restart keeps traded cash."""
        self.repo.open_mandate(datetime.now(timezone.utc), float(self.settings.cash_toman))
        mandate = self.repo.get_mandate()
        if mandate and mandate.get("initial_pure_grams") is None and self.portfolio.cash_toman <= STARTER_CASH + 1:
            self.portfolio.cash_toman = float(self.settings.cash_toman)

    def _restore_pending(self) -> None:
        """A restarted process still fills the last unfilled paper order."""
        rows = self.repo.signals(1)
        if not rows:
            return
        body = rows[0]
        if body.get("action") not in {"BUY", "SELL"} or not body.get("legs"):
            return
        stamp = str(body.get("ts") or "")
        ticks = self.repo.ticks(1)
        if not ticks or str(ticks[-1].get("ts") or "") != stamp:
            return
        if any(str(trade.get("ts") or "") > stamp for trade in self.repo.trades(20)):
            return
        parsed = datetime.fromisoformat(stamp) if stamp else None
        if parsed is not None and parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        self.pending = Signal(
            action=str(body["action"]),
            legs=tuple(Leg(str(leg["side"]), str(leg["instrument"]), float(leg["fraction"])) for leg in body["legs"]),
            confidence=float(body.get("confidence") or 0),
            expected_edge_bps=float(body.get("expected_edge_bps") or 0),
            reasons=tuple(body.get("reasons") or ()),
            ts=parsed,
        )

    def _lock_initial(self, obs: Observation) -> None:
        mandate = self.repo.get_mandate()
        if mandate is None or mandate.get("initial_pure_grams") is not None:
            return
        price = domestic_pure(obs) or intl_pure(obs)[0]
        if price is None or price <= 0:
            return
        weight = gram_wealth(self.portfolio.cash_toman, self.portfolio.pure_grams(), price)
        self.repo.set_initial_weight(weight, price)

    def _mark(self, obs: Observation, signal: Signal) -> None:
        price = domestic_pure(obs) or intl_pure(obs)[0]
        self.repo.save_mark(
            obs.ts,
            gram_wealth(self.portfolio.cash_toman, self.portfolio.pure_grams(), price),
            self.portfolio.pure_grams(),
            self.portfolio.cash_toman,
            price,
            signal.action,
        )

    async def fetch_once(self) -> dict:
        quotes, health = await self.hub.fetch_all()
        for status in health.values():
            self.repo.save_provider(status)
        asof = datetime.now(timezone.utc)
        states = self.book.build(quotes, asof)
        obs = observation_from_states(states, asof, self.settings)
        self._lock_initial(obs)
        self._remember(obs)
        feat = features_at(self.history, self.settings.strategy)
        signal = decide(feat, obs, self.portfolio, self.settings, self.index, self.history)
        self.repo.save_tick(asof, "live", payload_from(obs, feat, self.portfolio, signal, "live", self.settings, self.history))
        self._mark(obs, signal)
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
        self._lock_initial(obs)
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
        signal = decide(feat, obs, self.portfolio, self.settings, self.index, self.history)
        if signal.action in {"BUY", "SELL"} and signal.legs:
            self.pending = signal
        self.repo.save_tick(asof, "live", payload_from(obs, feat, self.portfolio, signal, "live", self.settings, self.history))
        self._mark(obs, signal)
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
    opened_at = result.bars[0].ts if result.bars else datetime.now(timezone.utc)
    repo.open_mandate(opened_at, float(settings.cash_toman))
    if result.gram_wealth_path and result.features:
        price = result.features[0].dom_pure or result.features[0].paxg_pure
        if price:
            repo.set_initial_weight(float(result.gram_wealth_path[0]), float(price))
    origin = result.origin
    for i, bar in enumerate(result.bars):
        obs = bar_observation(bar, settings)
        feat = result.features[i]
        signal = result.signals[i]
        pos = result.positions[i] if i < len(result.positions) else {}
        book = Portfolio(
            cash_toman=result.cash_path[i],
            grams_18k=float(pos.get("grams_18k") or 0),
            paxg_oz=float(pos.get("paxg_oz") or 0),
            xaut_oz=float(pos.get("xaut_oz") or 0),
        )
        body = payload_from(obs, feat, book, signal, origin, settings, [bar_observation(item, settings) for item in result.bars[: i + 1]])
        body["pure_grams"] = result.pure_grams[i]
        body["cash"] = result.cash_path[i]
        if pos:
            body.update(pos)
        body["gram_wealth"] = result.gram_wealth_path[i]
        body["synthetic"] = bool(bar.synthetic)
        repo.save_tick(bar.ts, origin, body)
        repo.save_signal(signal)
        mark_price = feat.dom_pure or feat.paxg_pure
        repo.save_mark(
            bar.ts,
            float(result.gram_wealth_path[i]),
            float(result.pure_grams[i]),
            float(result.cash_path[i]),
            None if mark_price is None else float(mark_price),
            signal.action,
        )
    for fill in result.fills:
        repo.save_trade(fill)
