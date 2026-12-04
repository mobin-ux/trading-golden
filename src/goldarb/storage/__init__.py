"""Open the durable store when the host provides one, and the file store otherwise."""

from __future__ import annotations

import os
from pathlib import Path

from goldarb.storage.sqlite_repo import Repository


def open_repository(path: str | Path) -> Repository:
    dsn = os.environ.get("DATABASE_URL", "").strip()
    if not dsn:
        return Repository(path)
    from goldarb.storage.postgres_repo import PostgresRepository

    return PostgresRepository(dsn)
