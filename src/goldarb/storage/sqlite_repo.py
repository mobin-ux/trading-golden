"""SQLite WAL repository. Postgres is used when the host provides DATABASE_URL."""

from __future__ import annotations

import json
import os
import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from goldarb.models import Fill, ProviderStatus, Signal, dumps_signal
from goldarb.storage.prices import price_rows
from goldarb.storage.snapshots import decode_snapshot, encode_snapshot, payload_problems, row_key, snapshot_sha


BACKUP_KEEP = 7


class Repository:
    driver = "sqlite"
    durable = False

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._integrity: dict[str, Any] | None = None
        self._integrity_at = 0.0
        self.migrate()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path, timeout=30, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA busy_timeout=5000")
        return conn

    def migrate(self) -> None:
        """Create missing tables and columns. Existing rows stay where they are."""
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
                CREATE TABLE IF NOT EXISTS backups (
                    id INTEGER PRIMARY KEY,
                    created_at TEXT NOT NULL,
                    sha256 TEXT NOT NULL,
                    tick_count INTEGER NOT NULL,
                    signal_count INTEGER NOT NULL,
                    trade_count INTEGER NOT NULL,
                    provider_count INTEGER NOT NULL,
                    body TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS ticks_ts ON ticks(ts);
                CREATE TABLE IF NOT EXISTS mandate (
                    id INTEGER PRIMARY KEY CHECK (id = 1),
                    opened_at TEXT NOT NULL,
                    cash_toman REAL NOT NULL,
                    initial_pure_grams REAL,
                    initial_price REAL
                );
                CREATE TABLE IF NOT EXISTS marks (
                    day TEXT PRIMARY KEY,
                    ts TEXT NOT NULL,
                    gram_wealth REAL NOT NULL,
                    pure_grams REAL NOT NULL,
                    cash REAL NOT NULL,
                    price REAL,
                    signal_action TEXT
                );
                CREATE TABLE IF NOT EXISTS prices (
                    id INTEGER PRIMARY KEY,
                    ts TEXT NOT NULL,
                    origin TEXT NOT NULL,
                    instrument TEXT NOT NULL,
                    bid REAL,
                    ask REAL,
                    mid REAL,
                    quality TEXT,
                    source TEXT,
                    basis TEXT,
                    quote_ts TEXT,
                    row_key TEXT NOT NULL UNIQUE
                );
                CREATE INDEX IF NOT EXISTS prices_instrument_ts ON prices(instrument, ts);
                CREATE INDEX IF NOT EXISTS prices_ts ON prices(ts);
                """
            )
            self._ensure_column(conn, "ticks", "row_key", "TEXT")
            self._ensure_column(conn, "signals", "row_key", "TEXT")
            self._ensure_column(conn, "trades", "row_key", "TEXT")
            conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS ticks_row_key ON ticks(row_key)")
            conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS signals_row_key ON signals(row_key)")
            conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS trades_row_key ON trades(row_key)")
            self._backfill_keys(conn)
            self._backfill_prices(conn)

    def _ensure_column(self, conn: sqlite3.Connection, table: str, column: str, decl: str) -> None:
        found = {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}
        if column not in found:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {decl}")

    def _backfill_keys(self, conn: sqlite3.Connection) -> None:
        for row in conn.execute("SELECT id, ts, origin, payload, row_key FROM ticks WHERE row_key IS NULL"):
            conn.execute(
                "UPDATE ticks SET row_key = ? WHERE id = ?",
                (row_key(row["ts"], row["origin"], row["payload"]), row["id"]),
            )
        for row in conn.execute("SELECT id, ts, action, body, row_key FROM signals WHERE row_key IS NULL"):
            conn.execute(
                "UPDATE signals SET row_key = ? WHERE id = ?",
                (row_key(row["ts"], row["action"], row["body"]), row["id"]),
            )
        for row in conn.execute(
            "SELECT id, ts, instrument, side, qty, price, notional_toman, row_key FROM trades WHERE row_key IS NULL"
        ):
            conn.execute(
                "UPDATE trades SET row_key = ? WHERE id = ?",
                (row_key(row["ts"], row["instrument"], row["side"], row["qty"], row["price"], row["notional_toman"]), row["id"]),
            )

    def clear(self) -> None:
        if self.durable and os.environ.get("GOLDARB_ALLOW_RESET") != "1":
            raise RuntimeError("refusing to erase the durable database")
        with self._lock, self._connect() as conn:
            conn.execute("DELETE FROM ticks")
            conn.execute("DELETE FROM signals")
            conn.execute("DELETE FROM trades")
            conn.execute("DELETE FROM providers")
            conn.execute("DELETE FROM marks")
            conn.execute("DELETE FROM prices")

    def save_tick(self, ts: datetime, origin: str, payload: dict[str, Any]) -> None:
        stamp = ts.isoformat()
        body = json.dumps(payload, default=str)
        key = row_key(stamp, origin, body)
        with self._lock, self._connect() as conn:
            conn.execute(
                "INSERT INTO ticks (ts, origin, payload, row_key) VALUES (?, ?, ?, ?) ON CONFLICT(row_key) DO NOTHING",
                (stamp, origin, body, key),
            )
            self._write_prices(conn, stamp, origin, payload)

    def save_signal(self, signal: Signal) -> None:
        stamp = signal.ts.isoformat() if signal.ts else ""
        body = json.dumps(dumps_signal(signal))
        key = row_key(stamp, signal.action, body)
        with self._lock, self._connect() as conn:
            conn.execute(
                """INSERT INTO signals (ts, action, edge_bps, confidence, body, row_key)
                   VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT(row_key) DO NOTHING""",
                (stamp, signal.action, signal.expected_edge_bps, signal.confidence, body, key),
            )

    def save_trade(self, fill: Fill) -> None:
        stamp = fill.ts.isoformat()
        key = row_key(stamp, fill.instrument, fill.side, fill.qty, fill.price, fill.notional_toman)
        with self._lock, self._connect() as conn:
            conn.execute(
                """INSERT INTO trades
                   (ts, instrument, side, qty, price, fee_toman, notional_toman, cash_after, pure_grams_after, row_key)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT(row_key) DO NOTHING""",
                (
                    stamp,
                    fill.instrument,
                    fill.side,
                    fill.qty,
                    fill.price,
                    fill.fee_toman,
                    fill.notional_toman,
                    fill.cash_after,
                    fill.pure_grams_after,
                    key,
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
        return [_tick(row) for row in reversed(rows)]

    def count_ticks(self) -> int:
        with self._lock, self._connect() as conn:
            return int(conn.execute("SELECT COUNT(*) FROM ticks").fetchone()[0])

    def count_prices(self) -> int:
        with self._lock, self._connect() as conn:
            return int(conn.execute("SELECT COUNT(*) FROM prices").fetchone()[0])

    def latest_prices(self) -> list[dict[str, Any]]:
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                """SELECT ts, origin, instrument, bid, ask, mid, quality, source, basis, quote_ts
                   FROM prices
                   WHERE id IN (SELECT MAX(id) FROM prices GROUP BY instrument)
                   ORDER BY instrument"""
            ).fetchall()
        return [dict(row) for row in rows]

    def price_history(self, instrument: str, limit: int = 600) -> list[dict[str, Any]]:
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                """SELECT ts, origin, instrument, bid, ask, mid, quality, source, basis, quote_ts
                   FROM prices WHERE instrument = ? ORDER BY id DESC LIMIT ?""",
                (instrument, limit),
            ).fetchall()
        return [dict(row) for row in reversed(rows)]

    def _write_prices(self, conn: sqlite3.Connection, ts: str, origin: str, payload: dict[str, Any]) -> None:
        for row in price_rows(ts, origin, payload):
            conn.execute(
                """INSERT INTO prices
                   (ts, origin, instrument, bid, ask, mid, quality, source, basis, quote_ts, row_key)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(row_key) DO NOTHING""",
                (
                    row["ts"],
                    row["origin"],
                    row["instrument"],
                    row["bid"],
                    row["ask"],
                    row["mid"],
                    row["quality"],
                    row["source"],
                    row["basis"],
                    row["quote_ts"],
                    row["row_key"],
                ),
            )

    def _backfill_prices(self, conn: sqlite3.Connection) -> None:
        """Copy quotes out of older tick payloads. Existing price rows stay."""
        ticks = int(conn.execute("SELECT COUNT(*) FROM ticks").fetchone()[0])
        if ticks == 0:
            return
        prices = int(conn.execute("SELECT COUNT(*) FROM prices").fetchone()[0])
        last_tick = conn.execute("SELECT ts FROM ticks ORDER BY id DESC LIMIT 1").fetchone()
        last_price = conn.execute("SELECT ts FROM prices ORDER BY id DESC LIMIT 1").fetchone()
        if (
            prices >= ticks
            and last_tick is not None
            and last_price is not None
            and last_price["ts"] >= last_tick["ts"]
        ):
            return
        last_id = 0
        while True:
            rows = conn.execute(
                "SELECT id, ts, origin, payload FROM ticks WHERE id > ? ORDER BY id LIMIT 300",
                (last_id,),
            ).fetchall()
            if not rows:
                break
            for row in rows:
                try:
                    payload = json.loads(row["payload"])
                except json.JSONDecodeError:
                    continue
                if isinstance(payload, dict):
                    self._write_prices(conn, row["ts"], row["origin"], payload)
            last_id = int(rows[-1]["id"])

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
                """SELECT ts, instrument, side, qty, price, fee_toman, notional_toman, cash_after, pure_grams_after
                   FROM trades ORDER BY id DESC LIMIT ?""",
                (limit,),
            ).fetchall()
        return [dict(row) for row in rows]

    def provider_rows(self) -> list[dict[str, Any]]:
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT name, state, detail, failures, latency_ms, ts FROM providers ORDER BY name"
            ).fetchall()
        return [dict(row) for row in rows]

    def integrity(self) -> dict[str, Any]:
        """Check tick payloads in pages so a dashboard poll does not load the whole book."""
        with self._lock, self._connect() as conn:
            counts = {
                "ticks": int(conn.execute("SELECT COUNT(*) FROM ticks").fetchone()[0]),
                "signals": int(conn.execute("SELECT COUNT(*) FROM signals").fetchone()[0]),
                "trades": int(conn.execute("SELECT COUNT(*) FROM trades").fetchone()[0]),
                "providers": int(conn.execute("SELECT COUNT(*) FROM providers").fetchone()[0]),
                "backups": int(conn.execute("SELECT COUNT(*) FROM backups").fetchone()[0]),
                "prices": int(conn.execute("SELECT COUNT(*) FROM prices").fetchone()[0]),
            }
        problems: list[str] = []
        last_id = 0
        while len(problems) < 20:
            with self._lock, self._connect() as conn:
                rows = [
                    dict(row)
                    for row in conn.execute(
                        "SELECT id, ts, origin, payload, row_key FROM ticks WHERE id > ? ORDER BY id LIMIT 300",
                        (last_id,),
                    )
                ]
            if not rows:
                break
            problems.extend(payload_problems(rows))
            last_id = int(rows[-1]["id"])
        report = {"ok": not problems, "problems": problems[:20], "counts": counts}
        self._integrity = report
        self._integrity_at = datetime.now(timezone.utc).timestamp()
        return report

    def get_mandate(self) -> dict[str, Any] | None:
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT opened_at, cash_toman, initial_pure_grams, initial_price FROM mandate WHERE id = 1"
            ).fetchone()
        return None if row is None else dict(row)

    def open_mandate(self, opened_at: datetime, cash_toman: float) -> bool:
        with self._lock, self._connect() as conn:
            cur = conn.execute(
                """INSERT INTO mandate (id, opened_at, cash_toman)
                   VALUES (1, ?, ?) ON CONFLICT(id) DO NOTHING""",
                (opened_at.isoformat(), cash_toman),
            )
            return cur.rowcount > 0

    def set_initial_weight(self, pure_grams: float, price: float) -> None:
        with self._lock, self._connect() as conn:
            conn.execute(
                """UPDATE mandate SET initial_pure_grams = ?, initial_price = ?
                   WHERE id = 1 AND initial_pure_grams IS NULL""",
                (pure_grams, price),
            )

    def save_mark(
        self,
        ts: datetime,
        gram_wealth: float,
        pure_grams: float,
        cash: float,
        price: float | None,
        signal_action: str | None,
    ) -> None:
        from goldarb.finance.periods import tehran_day

        with self._lock, self._connect() as conn:
            conn.execute(
                """INSERT INTO marks (day, ts, gram_wealth, pure_grams, cash, price, signal_action)
                   VALUES (?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(day) DO UPDATE SET
                     ts=excluded.ts, gram_wealth=excluded.gram_wealth, pure_grams=excluded.pure_grams,
                     cash=excluded.cash, price=excluded.price, signal_action=excluded.signal_action""",
                (tehran_day(ts), ts.isoformat(), gram_wealth, pure_grams, cash, price, signal_action),
            )

    def marks(self) -> list[dict[str, Any]]:
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT day, ts, gram_wealth, pure_grams, cash, price, signal_action FROM marks ORDER BY day"
            ).fetchall()
        return [dict(row) for row in rows]

    def status(self) -> dict[str, Any]:
        now = datetime.now(timezone.utc).timestamp()
        if self._integrity is None or now - self._integrity_at > 600:
            self.integrity()
        latest = self._latest_backup()
        assert self._integrity is not None
        counts = dict(self._integrity["counts"])
        counts["ticks"] = self.count_ticks()
        counts["prices"] = self.count_prices()
        return {
            "driver": self.driver,
            "durable": self.durable,
            "counts": counts,
            "ok": self._integrity["ok"],
            "latest_backup": None if latest is None else latest["created_at"],
        }

    def _all_ticks(self) -> list[dict[str, Any]]:
        """Read tick bodies in pages so a backup does not hold the book lock for the whole table."""
        ticks: list[dict[str, Any]] = []
        last_id = 0
        while True:
            with self._lock, self._connect() as conn:
                rows = conn.execute(
                    "SELECT id, ts, origin, payload, row_key FROM ticks WHERE id > ? ORDER BY id LIMIT 300",
                    (last_id,),
                ).fetchall()
            if not rows:
                break
            for row in rows:
                ticks.append({"ts": row["ts"], "origin": row["origin"], "payload": row["payload"], "row_key": row["row_key"]})
            last_id = int(rows[-1]["id"])
        return ticks

    def backup(self) -> dict[str, Any]:
        """Copy the live rows into a snapshot. Live tables are left untouched."""
        ticks = self._all_ticks()
        with self._lock, self._connect() as conn:
            signals = [dict(row) for row in conn.execute("SELECT ts, action, edge_bps, confidence, body, row_key FROM signals ORDER BY id")]
            trades = [
                dict(row)
                for row in conn.execute(
                    """SELECT ts, instrument, side, qty, price, fee_toman, notional_toman, cash_after, pure_grams_after, row_key
                       FROM trades ORDER BY id"""
                )
            ]
            providers = [dict(row) for row in conn.execute("SELECT name, state, detail, failures, latency_ms, ts FROM providers ORDER BY name")]
        encoded = encode_snapshot({"ticks": ticks, "signals": signals, "trades": trades, "providers": providers})
        digest = snapshot_sha(encoded)
        created = datetime.now(timezone.utc).isoformat()
        with self._lock, self._connect() as conn:
            conn.execute(
                """INSERT INTO backups
                   (created_at, sha256, tick_count, signal_count, trade_count, provider_count, body)
                   VALUES (?, ?, ?, ?, ?, ?, ?)""",
                (created, digest, len(ticks), len(signals), len(trades), len(providers), encoded),
            )
            stale = conn.execute(
                "SELECT id FROM backups ORDER BY id DESC LIMIT -1 OFFSET ?",
                (BACKUP_KEEP,),
            ).fetchall()
            for row in stale:
                conn.execute("DELETE FROM backups WHERE id = ?", (row["id"],))
            backup_id = int(conn.execute("SELECT MAX(id) FROM backups").fetchone()[0])
        self.integrity()
        return {"id": backup_id, "sha256": digest, "ticks": len(ticks), "signals": len(signals), "trades": len(trades)}

    def maybe_backup(self, min_new_ticks: int = 60) -> dict[str, Any] | None:
        latest = self._latest_backup()
        if latest is not None and self.count_ticks() - int(latest["tick_count"]) < min_new_ticks:
            return None
        return self.backup()

    def restore(self, backup_id: int) -> dict[str, int]:
        """Insert snapshot rows that are missing. Rows already stored stay, including newer ones."""
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT body, sha256 FROM backups WHERE id = ?", (backup_id,)).fetchone()
        if row is None:
            raise LookupError(f"backup {backup_id} is missing")
        if snapshot_sha(row["body"]) != row["sha256"]:
            raise ValueError("backup checksum does not match")
        payload = decode_snapshot(row["body"])
        inserted = {"ticks": 0, "signals": 0, "trades": 0, "providers": 0}
        with self._lock, self._connect() as conn:
            for tick in payload.get("ticks") or []:
                before = conn.execute("SELECT COUNT(*) FROM ticks").fetchone()[0]
                conn.execute(
                    "INSERT INTO ticks (ts, origin, payload, row_key) VALUES (?, ?, ?, ?) ON CONFLICT(row_key) DO NOTHING",
                    (tick["ts"], tick["origin"], tick["payload"], tick["row_key"]),
                )
                inserted["ticks"] += int(conn.execute("SELECT COUNT(*) FROM ticks").fetchone()[0] > before)
            for signal in payload.get("signals") or []:
                before = conn.execute("SELECT COUNT(*) FROM signals").fetchone()[0]
                conn.execute(
                    """INSERT INTO signals (ts, action, edge_bps, confidence, body, row_key)
                       VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT(row_key) DO NOTHING""",
                    (signal["ts"], signal["action"], signal.get("edge_bps"), signal.get("confidence"), signal["body"], signal["row_key"]),
                )
                inserted["signals"] += int(conn.execute("SELECT COUNT(*) FROM signals").fetchone()[0] > before)
            for trade in payload.get("trades") or []:
                before = conn.execute("SELECT COUNT(*) FROM trades").fetchone()[0]
                conn.execute(
                    """INSERT INTO trades
                       (ts, instrument, side, qty, price, fee_toman, notional_toman, cash_after, pure_grams_after, row_key)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT(row_key) DO NOTHING""",
                    (
                        trade["ts"],
                        trade["instrument"],
                        trade["side"],
                        trade["qty"],
                        trade["price"],
                        trade["fee_toman"],
                        trade["notional_toman"],
                        trade["cash_after"],
                        trade["pure_grams_after"],
                        trade["row_key"],
                    ),
                )
                inserted["trades"] += int(conn.execute("SELECT COUNT(*) FROM trades").fetchone()[0] > before)
            for provider in payload.get("providers") or []:
                current = conn.execute("SELECT ts FROM providers WHERE name = ?", (provider["name"],)).fetchone()
                if current is not None and (current["ts"] or "") >= (provider.get("ts") or ""):
                    continue
                conn.execute(
                    """INSERT INTO providers (name, state, detail, failures, latency_ms, ts)
                       VALUES (?, ?, ?, ?, ?, ?)
                       ON CONFLICT(name) DO UPDATE SET
                         state=excluded.state, detail=excluded.detail, failures=excluded.failures,
                         latency_ms=excluded.latency_ms, ts=excluded.ts""",
                    (
                        provider["name"],
                        provider["state"],
                        provider.get("detail"),
                        provider.get("failures"),
                        provider.get("latency_ms"),
                        provider.get("ts"),
                    ),
                )
                inserted["providers"] += 1
            self._backfill_prices(conn)
        self.integrity()
        return inserted

    def _latest_backup(self) -> sqlite3.Row | None:
        with self._lock, self._connect() as conn:
            return conn.execute(
                "SELECT id, created_at, tick_count, sha256 FROM backups ORDER BY id DESC LIMIT 1"
            ).fetchone()


def _tick(row: sqlite3.Row) -> dict[str, Any]:
    payload = json.loads(row["payload"])
    payload["ts"] = row["ts"]
    payload["origin"] = row["origin"]
    return payload
