"""SQLite WAL repository. The interface is small enough to replace with Postgres later."""

from __future__ import annotations

import json
import sqlite3
import threading
from datetime import datetime
from pathlib import Path
from typing import Any

from goldarb.models import Fill, ProviderStatus, Signal, dumps_signal


class Repository:
    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self.migrate()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path, timeout=30, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA busy_timeout=5000")
        return conn

    def migrate(self) -> None:
        with self._lock, self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS ticks (
                    id INTEGER PRIMARY KEY,
                    ts TEXT NOT NULL,
                    origin TEXT NOT NULL,
                    payload TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS signals (
                    id INTEGER PRIMARY KEY,
                    ts TEXT NOT NULL,
                    action TEXT NOT NULL,
                    edge_bps REAL,
                    confidence REAL,
                    body TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS trades (
                    id INTEGER PRIMARY KEY,
                    ts TEXT NOT NULL,
                    instrument TEXT NOT NULL,
                    side TEXT NOT NULL,
                    qty REAL NOT NULL,
                    price REAL NOT NULL,
                    fee_toman REAL NOT NULL,
                    notional_toman REAL NOT NULL,
                    cash_after REAL NOT NULL,
                    pure_grams_after REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS providers (
                    name TEXT PRIMARY KEY,
                    state TEXT NOT NULL,
                    detail TEXT,
                    failures INTEGER,
                    latency_ms REAL,
                    ts TEXT
                );
                CREATE INDEX IF NOT EXISTS ticks_ts ON ticks(ts);
                """
            )

    def clear(self) -> None:
        with self._lock, self._connect() as conn:
            conn.execute("DELETE FROM ticks")
            conn.execute("DELETE FROM signals")
            conn.execute("DELETE FROM trades")
            conn.execute("DELETE FROM providers")

    def save_tick(self, ts: datetime, origin: str, payload: dict[str, Any]) -> None:
        with self._lock, self._connect() as conn:
            conn.execute(
                "INSERT INTO ticks (ts, origin, payload) VALUES (?, ?, ?)",
                (ts.isoformat(), origin, json.dumps(payload, default=str)),
            )

    def save_signal(self, signal: Signal) -> None:
        ts = signal.ts.isoformat() if signal.ts else ""
        with self._lock, self._connect() as conn:
            conn.execute(
                "INSERT INTO signals (ts, action, edge_bps, confidence, body) VALUES (?, ?, ?, ?, ?)",
                (ts, signal.action, signal.expected_edge_bps, signal.confidence, json.dumps(dumps_signal(signal))),
            )

    def save_trade(self, fill: Fill) -> None:
        with self._lock, self._connect() as conn:
            conn.execute(
                """INSERT INTO trades
                   (ts, instrument, side, qty, price, fee_toman, notional_toman, cash_after, pure_grams_after)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    fill.ts.isoformat(),
                    fill.instrument,
                    fill.side,
                    fill.qty,
                    fill.price,
                    fill.fee_toman,
                    fill.notional_toman,
                    fill.cash_after,
                    fill.pure_grams_after,
                ),
            )

    def save_provider(self, status: ProviderStatus) -> None:
        with self._lock, self._connect() as conn:
            conn.execute(
                """INSERT INTO providers (name, state, detail, failures, latency_ms, ts)
                   VALUES (?, ?, ?, ?, ?, ?)
                   ON CONFLICT(name) DO UPDATE SET
                     state=excluded.state, detail=excluded.detail, failures=excluded.failures,
                     latency_ms=excluded.latency_ms, ts=excluded.ts""",
                (
                    status.name,
                    status.state,
                    status.detail,
                    status.failures,
                    status.latency_ms,
                    status.ts.isoformat() if status.ts else None,
                ),
            )

    def ticks(self, limit: int = 500) -> list[dict[str, Any]]:
        with self._lock, self._connect() as conn:
            rows = conn.execute("SELECT ts, origin, payload FROM ticks ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        out = []
        for row in reversed(rows):
            payload = json.loads(row["payload"])
            payload["ts"] = row["ts"]
            payload["origin"] = row["origin"]
            out.append(payload)
        return out

    def signals(self, limit: int = 40) -> list[dict[str, Any]]:
        with self._lock, self._connect() as conn:
            rows = conn.execute("SELECT ts, body FROM signals ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        out = []
        for row in rows:
            body = json.loads(row["body"])
            body["ts"] = row["ts"]
            out.append(body)
        return out

    def trades(self, limit: int = 40) -> list[dict[str, Any]]:
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT ts, instrument, side, qty, price, fee_toman, notional_toman, cash_after, pure_grams_after FROM trades ORDER BY id DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [dict(row) for row in rows]

    def provider_rows(self) -> list[dict[str, Any]]:
        with self._lock, self._connect() as conn:
            rows = conn.execute("SELECT name, state, detail, failures, latency_ms, ts FROM providers ORDER BY name").fetchall()
        return [dict(row) for row in rows]
