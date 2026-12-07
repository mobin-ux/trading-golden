"""Async HTTP with retries, a per-provider circuit breaker, and an optional proxy."""

from __future__ import annotations

import asyncio
import time
from datetime import datetime, timedelta, timezone

import httpx


class CircuitBreaker:
    def __init__(self, fail_threshold: int = 3, reset_seconds: int = 120) -> None:
        self.fail_threshold = fail_threshold
        self.reset_seconds = reset_seconds
        self.failures = 0
        self.open_until: datetime | None = None

    def allow(self, now: datetime | None = None) -> bool:
        now = now or datetime.now(timezone.utc)
        if self.open_until is None:
            return True
        if now >= self.open_until:
            return True
        return False

    @property
    def state(self) -> str:
        if self.open_until and datetime.now(timezone.utc) < self.open_until:
            return "open"
        if self.failures:
            return "half_open" if self.open_until else "closed"
        return "closed"

    def success(self) -> None:
        self.failures = 0
        self.open_until = None

    def failure(self, now: datetime | None = None) -> None:
        now = now or datetime.now(timezone.utc)
        self.failures += 1
        if self.failures >= self.fail_threshold:
            self.open_until = now + timedelta(seconds=self.reset_seconds)


def retryable(exc: Exception) -> bool:
    """Permanent client errors will not succeed on the next try."""
    if isinstance(exc, httpx.HTTPStatusError):
        code = exc.response.status_code
        return code == 408 or code == 429 or code >= 500
    return True


class HttpJson:
    def __init__(self, breaker: CircuitBreaker, proxy: str | None, timeout: float, retries: int) -> None:
        self.breaker = breaker
        self.proxy = proxy or None
        self.timeout = timeout
        self.retries = max(1, retries)

    async def get_json(self, url: str, headers: dict[str, str] | None = None, params: dict | None = None) -> tuple[object, float]:
        body, latency = await self._get(url, headers=headers, params=params)
        return body, latency

    async def get_text(self, url: str, headers: dict[str, str] | None = None, params: dict | None = None) -> tuple[str, float]:
        body, latency = await self._get(url, headers=headers, params=params, as_json=False)
        return str(body), latency

    async def _get(
        self,
        url: str,
        headers: dict[str, str] | None = None,
        params: dict | None = None,
        as_json: bool = True,
    ) -> tuple[object, float]:
        now = datetime.now(timezone.utc)
        if not self.breaker.allow(now):
            raise RuntimeError("circuit open")
        last: Exception | None = None
        started = time.perf_counter()
        for attempt in range(self.retries):
            try:
                async with httpx.AsyncClient(proxy=self.proxy, timeout=self.timeout, follow_redirects=True) as client:
                    response = await client.get(url, headers=headers, params=params)
                    response.raise_for_status()
                    payload = response.json() if as_json else response.text
                self.breaker.success()
                return payload, (time.perf_counter() - started) * 1000
            except Exception as exc:  # network, HTTP, JSON
                last = exc
                if not retryable(exc):
                    break
                if attempt + 1 < self.retries:
                    await asyncio.sleep(0.25 * (2**attempt))
        self.breaker.failure()
        assert last is not None
        raise last
