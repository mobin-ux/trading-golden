"""Hosting entrypoint. The publish step imports the FastAPI object named app."""

from __future__ import annotations

import asyncio
import logging
import os
from contextlib import asynccontextmanager
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import HTMLResponse

from goldarb.config import load_settings
from goldarb.session import Session
from goldarb.storage import open_repository
from goldarb.storage.sqlite_repo import Repository
from goldarb.web.app import create_app

log = logging.getLogger("goldarb.hosted")
# The page should not wait on every source. A slow fetch keeps running and still saves.
REFRESH_WAIT_SECONDS = 8.0


def database_path() -> Path:
    chosen = os.environ.get("GOLDARB_DB")
    if chosen:
        return Path(chosen)
    preferred = Path("data") / "goldarb.sqlite"
    try:
        preferred.parent.mkdir(parents=True, exist_ok=True)
        probe = preferred.parent / ".write-probe"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
        return preferred
    except OSError:
        return Path("/tmp/goldarb.sqlite")


def _stale(session: Session) -> bool:
    rows = session.repo.ticks(1)
    if not rows:
        return True
    raw = rows[-1].get("ts")
    if not raw:
        return True
    stamp = datetime.fromisoformat(str(raw))
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=timezone.utc)
    age = (datetime.now(timezone.utc) - stamp).total_seconds()
    return age >= session.settings.refresh_seconds


class _Store:
    """Open the book on the first request. Importing the app must not touch the network."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self._repo = None
        self._session: Session | None = None
        self._guard = threading.Lock()

    def repo(self):
        with self._guard:
            if self._repo is None:
                self._repo = _open_store(self.path)
            return self._repo

    def session(self, settings) -> Session:
        with self._guard:
            if self._repo is None:
                self._repo = _open_store(self.path)
            if self._session is None:
                self._session = Session(settings, self._repo)
            return self._session


class _RepoProxy:
    def __init__(self, store: _Store) -> None:
        self._store = store

    def __getattr__(self, name: str):
        return getattr(self._store.repo(), name)


def _open_store(path: Path):
    try:
        return open_repository(path)
    except Exception as exc:
        log.error("store unavailable (%s)", type(exc).__name__)
    fallback = Path("/tmp/goldarb.sqlite")
    if fallback != path:
        try:
            return Repository(fallback)
        except Exception as exc:
            log.error("temporary store unavailable (%s)", type(exc).__name__)
    raise RuntimeError("no store")


def _prefer_project_config() -> None:
    folder = Path(__file__).resolve().parent / "config"
    if (folder / "default.yaml").exists() and (folder / "symbols.yaml").exists():
        os.environ.setdefault("GOLDARB_CONFIG_DIR", str(folder))


def _maintenance_app() -> FastAPI:
    page = FastAPI()

    @page.api_route("/", methods=["GET", "HEAD"])
    @page.api_route("/{path:path}", methods=["GET", "HEAD"])
    def unavailable(path: str = ""):
        return HTMLResponse("<!doctype html><title>گلدآرب</title><p>گلدآرب الان در دسترس نیست.</p>")

    return page


def _note_refresh_failure(task: asyncio.Task) -> None:
    if task.cancelled():
        return
    exc = task.exception()
    if exc is not None:
        log.error("live refresh failed (%s)", type(exc).__name__)


async def finish_step(task: asyncio.Task, *, wait_seconds: float = REFRESH_WAIT_SECONDS):
    """Let a slow quote fetch finish after the page has already been sent."""
    try:
        return await asyncio.wait_for(asyncio.shield(task), timeout=wait_seconds)
    except TimeoutError:
        if task.done():
            return task.result()
        task.add_done_callback(_note_refresh_failure)
        return None


def build_app() -> object:
    _prefer_project_config()
    try:
        settings = load_settings()
    except Exception as exc:
        log.error("settings unavailable (%s)", type(exc).__name__)
        return _maintenance_app()
    store = _Store(database_path())
    lock = asyncio.Lock()
    last_attempt = 0.0
    current: asyncio.Task | None = None
    interval = max(float(settings.refresh_seconds), 30.0)

    async def refresh() -> None:
        nonlocal last_attempt, current
        async with lock:
            now = time.monotonic()
            busy = current is not None and not current.done()
            if busy or now - last_attempt < interval:
                return
            # Count the attempt before the network call. A timeout saves no tick
            # yet, and the next visitor must not start another paid fetch.
            last_attempt = now
        try:
            session = store.session(settings)
            if not _stale(session):
                return
            async with lock:
                if current is not None and not current.done():
                    return
                current = asyncio.create_task(session.step())
                task = current
            await finish_step(task)
        except Exception as exc:
            log.error("live refresh failed (%s)", type(exc).__name__)

    hosted = create_app(_RepoProxy(store), refresh=refresh)

    async def trade_loop() -> None:
        # One shared step per refresh interval, even when nobody has the page open.
        await asyncio.sleep(1)
        while True:
            try:
                await refresh()
            except Exception as exc:
                log.error("trade loop failed (%s)", type(exc).__name__)
            await asyncio.sleep(interval)

    previous = hosted.router.lifespan_context

    @asynccontextmanager
    async def lifespan(app):
        async with previous(app):
            task = None
            if not os.environ.get("PYTEST_CURRENT_TEST") and os.environ.get("GOLDARB_LIVE_LOOP") != "0":
                task = asyncio.create_task(trade_loop())
                app.state.trade_loop = task
            try:
                yield
            finally:
                if task is not None:
                    task.cancel()

    hosted.router.lifespan_context = lifespan
    return hosted


app = build_app()
