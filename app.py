"""Hosting entrypoint. The publish step imports the FastAPI object named app."""

from __future__ import annotations

import asyncio
import logging
import os
from datetime import datetime, timezone
from pathlib import Path

from goldarb.config import load_settings
from goldarb.session import Session
from goldarb.storage import open_repository
from goldarb.web.app import create_app

log = logging.getLogger("goldarb.hosted")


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


def build_app() -> object:
    settings = load_settings()
    session = Session(settings, open_repository(database_path()))
    lock = asyncio.Lock()

    async def refresh() -> None:
        try:
            if not _stale(session):
                return
            async with lock:
                if not _stale(session):
                    return
                await session.fetch_once()
        except Exception as exc:
            log.error("live refresh failed (%s)", type(exc).__name__)

    return create_app(session.repo, refresh=refresh)


app = build_app()
