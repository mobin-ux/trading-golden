"""FastAPI dashboard. Chart.js and the Persian font are vendored under /static."""

from __future__ import annotations

import ipaddress
import time
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from datetime import datetime, timezone

from goldarb.finance.periods import period_changes
from goldarb.finance.statements import statements
from goldarb.score import opportunity_score
from goldarb.storage.sqlite_repo import Repository

WEB = Path(__file__).resolve().parent
templates = Jinja2Templates(directory=str(WEB / "templates"))


class _Window:
    def __init__(self, per_minute: int, max_keys: int = 4096) -> None:
        self.per_minute = per_minute
        self.max_keys = max_keys
        self.hits: dict[str, list[float]] = {}

    def allow(self, key: str) -> bool:
        now = time.monotonic()
        recent = [stamp for stamp in self.hits.get(key, []) if now - stamp < 60]
        if len(recent) >= self.per_minute:
            if recent:
                self.hits[key] = recent
            else:
                self.hits.pop(key, None)
            return False
        recent.append(now)
        self.hits[key] = recent
        if len(self.hits) > self.max_keys:
            ranked = sorted(self.hits.items(), key=lambda item: item[1][-1] if item[1] else 0)
            for old, _stamps in ranked[: len(self.hits) - self.max_keys]:
                self.hits.pop(old, None)
        return True


def _proxy_peer(host: str) -> bool:
    text = host.strip()
    if text.startswith("[") and text.endswith("]"):
        text = text[1:-1]
    try:
        address = ipaddress.ip_address(text)
    except ValueError:
        return False
    return address.is_private or address.is_loopback or address.is_link_local


def client_key(request: Request) -> str:
    """One visitor, even when the socket peer is the shared proxy in front of the app."""
    peer = request.client.host if request.client else ""
    if not _proxy_peer(peer):
        return peer or "local"
    forwarded = request.headers.get("x-forwarded-for") or ""
    hops = [part.strip() for part in forwarded.split(",") if part.strip()]
    if hops:
        return hops[-1]
    real = (request.headers.get("x-real-ip") or "").strip()
    return real or peer or "local"


def _score_z(latest: dict, arb: dict | None) -> float | None:
    """Prefer the slow gap. A 40-bar z flips while a session-long bubble is still open."""
    values: list[float] = []
    for key in ("z_level", "z"):
        raw = latest.get(key)
        if raw is not None:
            values.append(float(raw))
    if arb and arb.get("cross_pct") is not None:
        values.append(float(arb["cross_pct"]))
    if not values:
        return None
    return max(values, key=abs)


def _feat(latest: dict):
    from goldarb.models import Features

    return Features(
        ready=latest.get("z") is not None or latest.get("z_level") is not None,
        x=latest.get("x"),
        z=latest.get("z"),
        z_level=latest.get("z_level"),
        theta_level=latest.get("theta_level"),
        ewma_vol=latest.get("ewma_vol"),
        momentum_x=latest.get("momentum_x"),
        variance_ratio=latest.get("variance_ratio"),
        usdt_gap_pct=latest.get("usdt_gap_pct"),
        bubble_free_pct=latest.get("bubble_free_pct"),
        paxg_premium_pct=latest.get("paxg_premium_pct"),
    )


def _tick_held(latest: dict) -> list[str]:
    held = []
    if float(latest.get("grams_18k") or 0) > 1e-12:
        held.append("gold_18k")
    if float(latest.get("paxg_oz") or 0) > 1e-12:
        held.append("paxg")
    if float(latest.get("xaut_oz") or 0) > 1e-12:
        held.append("xaut")
    return held


def _scan(latest: dict | None, ticks: list | None = None) -> dict | None:
    """The scan stored with the tick, or the same ranking rebuilt from stored mids."""
    if not latest:
        return None
    stored = latest.get("scan")
    plan = stored.get("plan") if isinstance(stored, dict) else None
    if (
        isinstance(stored, dict)
        and stored.get("venues")
        and isinstance(plan, dict)
        and "awaiting_confirmation" in plan
        and list(plan.get("held") or []) == _tick_held(latest)
        and list(stored.get("held") or []) == _tick_held(latest)
    ):
        return stored
    try:
        from goldarb.config import load_settings
        from goldarb.analytics.scan import scan
        from goldarb.models import Portfolio
        from goldarb.observe import observation_from_payload

        obs = observation_from_payload(latest)
        book = Portfolio(
            cash_toman=float(latest.get("cash") or 0),
            grams_18k=float(latest.get("grams_18k") or 0),
            paxg_oz=float(latest.get("paxg_oz") or 0),
            xaut_oz=float(latest.get("xaut_oz") or 0),
        )
        history = [observation_from_payload(row) for row in (ticks or []) if row.get("ts")]
        return scan(obs, book, load_settings(), _feat(latest), history)
    except Exception:
        return stored if isinstance(stored, dict) else None


def _arb(latest: dict | None, ticks: list | None = None) -> dict | None:
    """The plan stored with the tick, or the same math on an older tick that has only mids."""
    if not latest:
        return None
    stored = latest.get("arb")
    if (
        isinstance(stored, dict)
        and stored.get("hurdle_bps") is not None
        and "confirmed" in stored
        and "awaiting_confirmation" in stored
        and list(stored.get("held") or []) == _tick_held(latest)
    ):
        return stored
    try:
        from goldarb.config import load_settings
        from goldarb.models import Portfolio
        from goldarb.observe import observation_from_payload
        from goldarb.strategy.arbitrage import assess

        obs = observation_from_payload(latest)
        book = Portfolio(
            cash_toman=float(latest.get("cash") or 0),
            grams_18k=float(latest.get("grams_18k") or 0),
            paxg_oz=float(latest.get("paxg_oz") or 0),
            xaut_oz=float(latest.get("xaut_oz") or 0),
        )
        history = [observation_from_payload(row) for row in (ticks or []) if row.get("ts")]
        return assess(obs, book, load_settings(), _feat(latest), history)
    except Exception:
        return stored if isinstance(stored, dict) else None


def _book(ticks: list, fills: list, mandate: dict | None, marks: list, latest: dict | None) -> dict:
    book = statements(ticks, fills)
    opened = None if mandate is None else mandate.get("initial_pure_grams")
    stamp = None
    if latest and latest.get("ts"):
        stamp = datetime.fromisoformat(str(latest["ts"]))
        if stamp.tzinfo is None:
            stamp = stamp.replace(tzinfo=timezone.utc)
    book["mandate"] = None if mandate is None else {
        "opened_at": mandate.get("opened_at"),
        "cash_toman": mandate.get("cash_toman"),
        "initial_pure_grams": opened,
        "initial_price": mandate.get("initial_price"),
    }
    book["periods"] = period_changes(marks, book["wealth"]["gram_wealth"], opened, stamp or datetime.now(timezone.utc))
    if opened is not None and book["wealth"]["gram_wealth"] is not None:
        delta = book["wealth"]["gram_wealth"] - opened
        book["since_open"] = {"delta": delta, "pct": None if opened == 0 else delta / opened}
    else:
        book["since_open"] = {"delta": None, "pct": None}
    return book


def create_app(repo: Repository, rate_per_minute: int = 120, refresh=None) -> FastAPI:
    app = FastAPI(title="گلدآرب")
    limiter = _Window(rate_per_minute)
    app.mount("/static", StaticFiles(directory=str(WEB / "static")), name="static")

    if refresh is not None:

        @app.middleware("http")
        async def live_refresh(request: Request, call_next):
            if request.url.path == "/api/dashboard":
                await refresh()
            return await call_next(request)

    @app.middleware("http")
    async def rate_limit(request: Request, call_next):
        path = request.url.path
        if path == "/" or path.startswith("/api"):
            if not limiter.allow(client_key(request)):
                return JSONResponse({"error": "درخواست بیش از حد است. کمی بعد دوباره تلاش کنید."}, status_code=429)
        return await call_next(request)

    @app.get("/", response_class=HTMLResponse)
    def index(request: Request):
        return templates.TemplateResponse(request, "index.html", {"title": "goldarb"})

    @app.get("/favicon.ico", include_in_schema=False)
    def favicon():
        icon = (
            "<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 32 32'>"
            "<rect width='32' height='32' rx='6' fill='#12110e'/>"
            "<circle cx='16' cy='16' r='7' fill='#e6c36a'/></svg>"
        )
        return Response(content=icon, media_type="image/svg+xml")

    @app.get("/api/dashboard")
    def dashboard():
        try:
            return _dashboard()
        except Exception:
            return JSONResponse({"error": "خواندن دفتر ناموفق بود."}, status_code=500)

    def _dashboard():
        ticks = repo.ticks(600)
        fills = repo.trades(400)
        latest = ticks[-1] if ticks else None
        mandate = repo.get_mandate() if hasattr(repo, "get_mandate") else None
        marks = repo.marks() if hasattr(repo, "marks") else []
        origin = latest.get("origin") if latest else None
        score = None
        if latest:
            score = opportunity_score(_score_z(latest, _arb(latest, ticks)), latest.get("edge_bps"), latest.get("quality"))
        gold_series = [row.get("gold_18k") for row in ticks]
        stored_gold = repo.price_history("gold_18k", len(ticks) or 600) if hasattr(repo, "price_history") else []
        if stored_gold and len(stored_gold) == len(ticks):
            gold_series = [row.get("mid") for row in stored_gold]
        return {
            "origin": origin,
            "score": score,
            "arb": _arb(latest, ticks),
            "scan": _scan(latest, ticks),
            "kpis": latest,
            "prices": repo.latest_prices() if hasattr(repo, "latest_prices") else [],
            "series": {
                "ts": [row.get("ts") for row in ticks],
                "gold": gold_series,
                "fair_free": [row.get("fair_free") for row in ticks],
                "fair_usdt": [row.get("fair_usdt") for row in ticks],
                "x": [row.get("x") for row in ticks],
                "x_mean": [row.get("x_mean") for row in ticks],
                "x_upper": [row.get("x_upper") for row in ticks],
                "x_lower": [row.get("x_lower") for row in ticks],
                "pure_grams": [row.get("pure_grams") for row in ticks],
                "actions": [row.get("signal_action") for row in ticks],
            },
            "signals": repo.signals(25),
            "trades": fills[:25],
            "books": _book(ticks, fills, mandate, marks, latest),
            "providers": [
                row
                for row in repo.provider_rows()
                if not (row.get("state") == "skipped" and "is not set" in str(row.get("detail") or ""))
            ],
            "storage": repo.status() if hasattr(repo, "status") else None,
        }

    @app.get("/api/health")
    def health():
        try:
            ticks = repo.count_ticks() if hasattr(repo, "count_ticks") else len(repo.ticks(1))
            latest = repo.ticks(1)
        except Exception:
            return JSONResponse({"ok": False, "error": "خواندن دفتر ناموفق بود."}, status_code=500)
        stamp = latest[-1].get("ts") if latest else None
        return {"ok": True, "ticks": ticks, "ts": stamp}

    @app.middleware("http")
    async def head_as_get(request: Request, call_next):
        # This FastAPI build lists only GET, so a HEAD probe would be a 405.
        if request.method != "HEAD":
            return await call_next(request)
        request.scope["method"] = "GET"
        response = await call_next(request)
        headers = {key: value for key, value in response.headers.items() if key.lower() != "content-length"}
        return Response(status_code=response.status_code, headers=headers)

    return app
