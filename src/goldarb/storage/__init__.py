"""Open the durable store when the host provides one, and the file store otherwise."""

from __future__ import annotations

import logging
import os
from pathlib import Path

from goldarb.storage.sqlite_repo import Repository

log = logging.getLogger("goldarb.storage")


def open_repository(path: str | Path) -> Repository:
    dsn = os.environ.get("DATABASE_URL", "").strip()
    if not dsn:
        return Repository(path)
    last = "Error"
    for _attempt in range(2):
        try:
            from goldarb.storage.postgres_repo import PostgresRepository

            return PostgresRepository(dsn)
        except Exception as exc:
            # The exception text can contain the connection string. Keep that out of the log.
            last = type(exc).__name__
    log.error("postgres unavailable (%s); using the local file store", last)
    return Repository(path)
