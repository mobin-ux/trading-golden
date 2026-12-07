"""Live providers. Failures stay inside the provider and become health rows."""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timezone

import httpx

from goldarb.config import Settings
from goldarb.models import ProviderStatus, RawQuote
from goldarb.parsers.brsapi import parse_brsapi
from goldarb.parsers.navasan import parse_navasan
from goldarb.parsers.nobitex import parse_nobitex_orderbook, parse_nobitex_stats
from goldarb.parsers.tabangohar import parse_tabangohar_html, parse_tabangohar_live
from goldarb.parsers.tgju import parse_tgju
from goldarb.parsers.xau import (
    parse_binance_bookticker,
    parse_goldapi,
    parse_goldspot,
    parse_metalsdev,
    parse_swissquote,
    parse_yahoo_chart,
)
from goldarb.providers.http import CircuitBreaker, HttpJson

log = logging.getLogger("goldarb.providers")


def _soft_failure(exc: Exception) -> str:
    """A source this server cannot use. It is not a bad price."""
    if isinstance(exc, httpx.HTTPStatusError) and exc.response is not None and exc.response.status_code == 451:
        return "not offered in this region"
    if isinstance(exc, httpx.TransportError):
        return "unreachable"
    return ""

NOBITEX_SYMBOLS = ("USDTIRT", "PAXGIRT", "XAUTIRT", "PAXGUSDT")


class ProviderHub:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        http = settings.http
        self.breakers = {
            name: CircuitBreaker(int(http["fail_threshold"]), int(http["reset_seconds"]))
            for name in settings.providers
        }
        self.status: dict[str, ProviderStatus] = {}

    def _client(self, name: str) -> HttpJson:
        cfg = self.settings.providers[name]
        return HttpJson(
            self.breakers[name],
            cfg.get("proxy"),
            float(cfg.get("timeout_seconds", 12)),
            int(cfg.get("retries", 3)),
        )

    def _skip(self, name: str, detail: str) -> tuple[list[RawQuote], ProviderStatus]:
        status = ProviderStatus(name=name, state="skipped", detail=detail, ts=datetime.now(timezone.utc))
        self.status[name] = status
        return [], status

    async def _run(self, name: str, coro) -> tuple[list[RawQuote], ProviderStatus]:
        cfg = self.settings.providers[name]
        if not cfg.get("enabled", True):
            return self._skip(name, "disabled")
        try:
            quotes, latency = await coro
            status = ProviderStatus(
                name=name,
                state="ok",
                detail=f"{len(quotes)} quotes",
                failures=self.breakers[name].failures,
                latency_ms=latency,
                ts=datetime.now(timezone.utc),
            )
        except Exception as exc:
            soft = _soft_failure(exc)
            if soft:
                return self._skip(name, soft)
            detail = str(exc).strip()[:240] or exc.__class__.__name__
            for secret in self.settings.secrets.values():
                if secret:
                    detail = detail.replace(secret, "***")
            status = ProviderStatus(
                name=name,
                state="open" if self.breakers[name].state == "open" else "error",
                detail=detail,
                failures=self.breakers[name].failures,
                ts=datetime.now(timezone.utc),
            )
            quotes = []
            log.warning("%s failed: %s", name, status.detail)
        self.status[name] = status
        return quotes, status

    async def fetch_all(self) -> tuple[list[RawQuote], dict[str, ProviderStatus]]:
        batches = [
            self.tabangohar(),
            self.tgju(),
            self.brsapi(),
            self.navasan(),
            self.nobitex(),
            self.swissquote(),
            self.goldspot(),
            self.binance(),
            self.yahoo(),
            self.goldapi(),
            self.metalsdev(),
        ]
        quotes: list[RawQuote] = []
        # One slow source must not hold up the others. gather keeps this order.
        for found, _status in await asyncio.gather(*batches):
            quotes.extend(found)
        return quotes, dict(self.status)

    async def tabangohar(self):
        async def run():
            cfg = self.settings.providers["tabangohar"]
            client = self._client("tabangohar")
            headers = {"User-Agent": "Mozilla/5.0 goldarb/0.1", "Accept": "application/json, text/html"}
            quote = None
            latency = 0.0
            try:
                payload, latency = await client.get_json(cfg["live_url"], headers=headers)
                quote = parse_tabangohar_live(payload)
            except Exception:
                quote = None
            if quote is None:
                html, extra = await client.get_text(cfg["url"], headers={**headers, "Accept": "text/html"})
                quote = parse_tabangohar_html(html)
                latency += extra
            if quote is None:
                raise RuntimeError("tabangohar price missing")
            return [quote], latency

        return await self._run("tabangohar", run())

    async def tgju(self):
        async def run():
            payload, latency = await self._client("tgju").get_json(self.settings.providers["tgju"]["url"])
            return parse_tgju(payload, self.settings.symbols["tgju"]), latency

        return await self._run("tgju", run())

    async def brsapi(self):
        key = self.settings.secret(self.settings.providers["brsapi"].get("api_key_env"))
        if not key:
            return self._skip("brsapi", "BRSAPI_KEY is not set")

        async def run():
            url = self.settings.providers["brsapi"]["url"]
            payload, latency = await self._client("brsapi").get_json(url, params={"key": key})
            return parse_brsapi(payload, self.settings.symbols["brsapi"]), latency

        return await self._run("brsapi", run())

    async def navasan(self):
        key = self.settings.secret(self.settings.providers["navasan"].get("api_key_env"))
        if not key:
            return self._skip("navasan", "NAVASAN_KEY is not set")

        async def run():
            url = self.settings.providers["navasan"]["url"]
            unit = self.settings.providers["navasan"].get("unit", "toman")
            payload, latency = await self._client("navasan").get_json(url, params={"api_key": key})
            return parse_navasan(payload, self.settings.symbols["navasan"], unit=unit), latency

        return await self._run("navasan", run())

    async def nobitex(self):
        async def run():
            client = self._client("nobitex")
            cfg = self.settings.providers["nobitex"]
            quotes: list[RawQuote] = []
            errors: list[str] = []
            started = datetime.now(timezone.utc)
            headers = {"Accept": "application/json", "User-Agent": "goldarb/0.1"}

            async def one(symbol: str) -> tuple[RawQuote | None, str | None]:
                spec = self.settings.symbols["nobitex_orderbook"][symbol]
                url = cfg["orderbook_url"].format(symbol=symbol)
                try:
                    payload, _latency = await client.get_json(url, headers=headers)
                    return parse_nobitex_orderbook(payload, instrument=spec["instrument"], unit=spec["unit"]), None
                except Exception as exc:
                    return None, f"{symbol}:{exc.__class__.__name__}"

            for quote, error in await asyncio.gather(*(one(symbol) for symbol in NOBITEX_SYMBOLS)):
                if quote:
                    quotes.append(quote)
                elif error:
                    errors.append(error)
            # Stats is the fallback when an orderbook (notably USDTIRT) is blocked.
            missing = {spec["instrument"] for spec in self.settings.symbols["nobitex_orderbook"].values()} - {q.instrument for q in quotes}
            if missing:
                payload, _latency = await client.get_json(cfg["stats_url"], headers={"Accept": "application/json", "User-Agent": "goldarb/0.1"})
                for quote in parse_nobitex_stats(payload, self.settings.symbols["nobitex_stats"]):
                    if quote.instrument in missing:
                        quotes.append(quote)
            if not quotes:
                raise RuntimeError("nobitex empty " + ",".join(errors))
            latency = (datetime.now(timezone.utc) - started).total_seconds() * 1000
            return quotes, latency

        return await self._run("nobitex", run())

    async def swissquote(self):
        async def run():
            cfg = self.settings.providers["swissquote"]
            payload, latency = await self._client("swissquote").get_json(cfg["url"])
            quote = parse_swissquote(payload, profile=cfg.get("profile", "prime"))
            return ([quote] if quote else []), latency

        return await self._run("swissquote", run())

    async def goldspot(self):
        async def run():
            cfg = self.settings.providers["goldspot"]
            payload, latency = await self._client("goldspot").get_json(
                cfg["url"],
                headers={"User-Agent": "Mozilla/5.0 goldarb/0.1", "Accept": "application/json"},
            )
            quote = parse_goldspot(payload)
            return ([quote] if quote else []), latency

        return await self._run("goldspot", run())

    async def binance(self):
        async def run():
            payload, latency = await self._client("binance").get_json(self.settings.providers["binance"]["url"])
            quote = parse_binance_bookticker(payload)
            return ([quote] if quote else []), latency

        return await self._run("binance", run())

    async def yahoo(self):
        async def run():
            payload, latency = await self._client("yahoo").get_json(
                self.settings.providers["yahoo"]["url"],
                headers={"User-Agent": "Mozilla/5.0 goldarb/0.1"},
            )
            quote = parse_yahoo_chart(payload)
            return ([quote] if quote else []), latency

        return await self._run("yahoo", run())

    async def goldapi(self):
        key = self.settings.secret(self.settings.providers["goldapi"].get("api_key_env"))
        if not key:
            return self._skip("goldapi", "GOLDAPI_KEY is not set")

        async def run():
            payload, latency = await self._client("goldapi").get_json(
                self.settings.providers["goldapi"]["url"],
                headers={"x-access-token": key, "Accept": "application/json"},
            )
            quote = parse_goldapi(payload)
            return ([quote] if quote else []), latency

        return await self._run("goldapi", run())

    async def metalsdev(self):
        key = self.settings.secret(self.settings.providers["metalsdev"].get("api_key_env"))
        if not key:
            return self._skip("metalsdev", "METALS_DEV_KEY is not set")

        async def run():
            payload, latency = await self._client("metalsdev").get_json(
                self.settings.providers["metalsdev"]["url"],
                params={"api_key": key, "currency": "USD", "unit": "toz"},
            )
            quote = parse_metalsdev(payload)
            return ([quote] if quote else []), latency

        return await self._run("metalsdev", run())
