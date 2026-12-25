"""Postgres store. The host owns the database; deploys only add tables and columns."""

from __future__ import annotations

import json
import os
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from goldarb.config import ROOT
from goldarb.models import Fill, ProviderStatus, Signal, dumps_signal
from goldarb.storage.prices import price_rows
from goldarb.storage.snapshots import decode_snapshot, encode_snapshot, payload_problems, row_key, snapshot_sha
from goldarb.storage.sqlite_repo import BACKUP_KEEP


def _statements(text: str) -> list[str]:
    return [part.strip() for part in text.split(";") if part.strip()]


def migration_files() -> list[Path]:
    """The SQL files travel with the project. An installed package may not sit next to them."""
    candidates = [
        Path.cwd() / "migrations",
        Path(__file__).resolve().parents[3] / "migrations",
        ROOT / "migrations",
        Path(__file__).resolve().parent.parent / "migrations",
    ]
    for folder in candidates:
        files = sorted(folder.glob("*.sql")) if folder.is_dir() else []
        if files:
            return files
    return []


def connect(dsn: str):
    import psycopg
    from psycopg.rows import dict_row

    # prepare_threshold=None keeps a transaction pooler from reusing a dead prepared statement.
    return psycopg.connect(
        dsn,
        autocommit=True,
        row_factory=dict_row,
        prepare_threshold=None,
        connect_timeout=5,
    )


class PostgresRepository:
    driver = "postgres"
    durable = True

    def __init__(self, dsn: str) -> None:
        self._dsn = dsn
        self._lock = threading.Lock()
        self._connection = None
        self._integrity: dict[str, Any] | None = None
        self._integrity_at = 0.0
        self.migrate()

    def _conn(self):
        if self._connection is not None and not self._connection.closed:
            try:
                self._connection.execute("select 1")
                return self._connection
            except Exception:
                try:
                    self._connection.close()
                except Exception:
                    pass
                self._connection = None
        self._connection = connect(self._dsn)
        return self._connection

    def migrate(self) -> None:
        direct = os.environ.get("DATABASE_URL_UNPOOLED", "").strip() or self._dsn
        conn = connect(direct)
        try:
            with conn.transaction():
                conn.execute("select pg_advisory_xact_lock(7272741)")
                conn.execute(
                    """create table if not exists schema_migrations (
                        name text primary key,
                        applied_at timestamptz not null default now()
                    )"""
                )
                done = {row["name"] for row in conn.execute("select name from schema_migrations").fetchall()}
                files = migration_files()
                if not files:
                    raise RuntimeError("migration files are missing")
                for path in files:
                    if path.name in done:
                        continue
                    for statement in _statements(path.read_text(encoding="utf-8")):
                        lowered = statement.lower()
                        if any(token in lowered for token in ("drop table", "drop column", "truncate", "delete from")):
                            raise RuntimeError(f"refusing destructive statement in {path.name}")
                        conn.execute(statement)
                    conn.execute("insert into schema_migrations (name) values (%s)", (path.name,))
            self._backfill_prices(conn)
        finally:
            conn.close()

    def clear(self) -> None:
        if os.environ.get("GOLDARB_ALLOW_RESET") != "1":
            raise RuntimeError("refusing to erase the durable database")
        with self._lock:
            conn = self._conn()
            conn.execute("delete from ticks")
            conn.execute("delete from signals")
            conn.execute("delete from trades")
            conn.execute("delete from providers")
            conn.execute("delete from marks")
            conn.execute("delete from prices")

    def save_tick(self, ts: datetime, origin: str, payload: dict[str, Any]) -> None:
        stamp = ts.isoformat()
        body = json.dumps(payload, default=str)
        key = row_key(stamp, origin, body)
        with self._lock:
            conn = self._conn()
            conn.execute(
                """insert into ticks (ts, origin, payload, row_key) values (%s, %s, %s, %s)
                   on conflict (row_key) do nothing""",
                (stamp, origin, body, key),
            )
            self._write_prices(conn, stamp, origin, payload)

    def save_signal(self, signal: Signal) -> None:
        stamp = signal.ts.isoformat() if signal.ts else ""
        body = json.dumps(dumps_signal(signal))
        key = row_key(stamp, signal.action, body)
        with self._lock:
            self._conn().execute(
                """insert into signals (ts, action, edge_bps, confidence, body, row_key)
                   values (%s, %s, %s, %s, %s, %s) on conflict (row_key) do nothing""",
                (stamp, signal.action, signal.expected_edge_bps, signal.confidence, body, key),
            )

    def save_trade(self, fill: Fill) -> None:
        stamp = fill.ts.isoformat()
        key = row_key(stamp, fill.instrument, fill.side, fill.qty, fill.price, fill.notional_toman)
        with self._lock:
            self._conn().execute(
                """insert into trades
                   (ts, instrument, side, qty, price, fee_toman, notional_toman, cash_after, pure_grams_after, row_key)
                   values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                   on conflict (row_key) do nothing""",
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
        with self._lock:
            self._conn().execute(
                """insert into providers (name, state, detail, failures, latency_ms, ts)
                   values (%s, %s, %s, %s, %s, %s)
                   on conflict (name) do update set
                     state = excluded.state, detail = excluded.detail, failures = excluded.failures,
                     latency_ms = excluded.latency_ms, ts = excluded.ts""",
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
        with self._lock:
            rows = self._conn().execute(
                "select ts, origin, payload from ticks order by id desc limit %s", (limit,)
            ).fetchall()
        out = []
        for row in reversed(rows):
            payload = json.loads(row["payload"])
            payload["ts"] = row["ts"]
            payload["origin"] = row["origin"]
            out.append(payload)
        return out

    def count_ticks(self) -> int:
        with self._lock:
            return int(self._conn().execute("select count(*) as n from ticks").fetchone()["n"])

    def count_prices(self) -> int:
        with self._lock:
            return int(self._conn().execute("select count(*) as n from prices").fetchone()["n"])

    def latest_prices(self) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn().execute(
                """select ts, origin, instrument, bid, ask, mid, quality, source, basis, quote_ts
                   from prices
                   where id in (select max(id) from prices group by instrument)
                   order by instrument"""
            ).fetchall()
        return [dict(row) for row in rows]

    def price_history(self, instrument: str, limit: int = 600) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn().execute(
                """select ts, origin, instrument, bid, ask, mid, quality, source, basis, quote_ts
                   from prices where instrument = %s order by id desc limit %s""",
                (instrument, limit),
            ).fetchall()
        return [dict(row) for row in reversed(rows)]

    def _write_prices(self, conn, ts: str, origin: str, payload: dict[str, Any]) -> None:
        for row in price_rows(ts, origin, payload):
            conn.execute(
                """insert into prices
                   (ts, origin, instrument, bid, ask, mid, quality, source, basis, quote_ts, row_key)
                   values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                   on conflict (row_key) do nothing""",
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

    def _backfill_prices(self, conn) -> None:
        """Copy quotes out of older tick payloads. Existing price rows stay."""
        ticks = int(conn.execute("select count(*) as n from ticks").fetchone()["n"])
        if ticks == 0:
            return
        prices = int(conn.execute("select count(*) as n from prices").fetchone()["n"])
        last_tick = conn.execute("select ts from ticks order by id desc limit 1").fetchone()
        last_price = conn.execute("select ts from prices order by id desc limit 1").fetchone()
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
                "select id, ts, origin, payload from ticks where id > %s order by id limit 300",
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
        with self._lock:
            rows = self._conn().execute(
                "select ts, body from signals order by id desc limit %s", (limit,)
            ).fetchall()
        out = []
        for row in rows:
            body = json.loads(row["body"])
            body["ts"] = row["ts"]
            out.append(body)
        return out

    def trades(self, limit: int = 40) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn().execute(
                """select ts, instrument, side, qty, price, fee_toman, notional_toman, cash_after, pure_grams_after
                   from trades order by id desc limit %s""",
                (limit,),
            ).fetchall()
        return [dict(row) for row in rows]

    def provider_rows(self) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn().execute(
                "select name, state, detail, failures, latency_ms, ts from providers order by name"
            ).fetchall()
        return [dict(row) for row in rows]

    def integrity(self) -> dict[str, Any]:
        """Check tick payloads in pages so a dashboard poll does not load the whole book."""
        with self._lock:
            conn = self._conn()
            counts = {
                "ticks": int(conn.execute("select count(*) as n from ticks").fetchone()["n"]),
                "signals": int(conn.execute("select count(*) as n from signals").fetchone()["n"]),
                "trades": int(conn.execute("select count(*) as n from trades").fetchone()["n"]),
                "providers": int(conn.execute("select count(*) as n from providers").fetchone()["n"]),
                "backups": int(conn.execute("select count(*) as n from backups").fetchone()["n"]),
                "prices": int(conn.execute("select count(*) as n from prices").fetchone()["n"]),
            }
        problems: list[str] = []
        last_id = 0
        while len(problems) < 20:
            with self._lock:
                rows = [
                    dict(row)
                    for row in self._conn().execute(
                        "select id, ts, origin, payload, row_key from ticks where id > %s order by id limit 300",
                        (last_id,),
                    ).fetchall()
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
        with self._lock:
            row = self._conn().execute(
                "select opened_at, cash_toman, initial_pure_grams, initial_price from mandate where id = 1"
            ).fetchone()
        return None if row is None else dict(row)

    def open_mandate(self, opened_at: datetime, cash_toman: float) -> bool:
        with self._lock:
            cur = self._conn().execute(
                """insert into mandate (id, opened_at, cash_toman)
                   values (1, %s, %s) on conflict (id) do nothing""",
                (opened_at.isoformat(), cash_toman),
            )
            return cur.rowcount > 0

    def set_initial_weight(self, pure_grams: float, price: float) -> None:
        with self._lock:
            self._conn().execute(
                """update mandate set initial_pure_grams = %s, initial_price = %s
                   where id = 1 and initial_pure_grams is null""",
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

        with self._lock:
            self._conn().execute(
                """insert into marks (day, ts, gram_wealth, pure_grams, cash, price, signal_action)
                   values (%s, %s, %s, %s, %s, %s, %s)
                   on conflict (day) do update set
                     ts = excluded.ts, gram_wealth = excluded.gram_wealth, pure_grams = excluded.pure_grams,
                     cash = excluded.cash, price = excluded.price, signal_action = excluded.signal_action""",
                (tehran_day(ts), ts.isoformat(), gram_wealth, pure_grams, cash, price, signal_action),
            )

    def marks(self) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn().execute(
                "select day, ts, gram_wealth, pure_grams, cash, price, signal_action from marks order by day"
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
            with self._lock:
                rows = self._conn().execute(
                    "select id, ts, origin, payload, row_key from ticks where id > %s order by id limit 300",
                    (last_id,),
                ).fetchall()
            if not rows:
                break
            for row in rows:
                ticks.append({"ts": row["ts"], "origin": row["origin"], "payload": row["payload"], "row_key": row["row_key"]})
            last_id = int(rows[-1]["id"])
        return ticks

    def backup(self) -> dict[str, Any]:
        ticks = self._all_ticks()
        with self._lock:
            conn = self._conn()
            signals = [
                dict(row)
                for row in conn.execute(
                    "select ts, action, edge_bps, confidence, body, row_key from signals order by id"
                ).fetchall()
            ]
            trades = [
                dict(row)
                for row in conn.execute(
                    """select ts, instrument, side, qty, price, fee_toman, notional_toman, cash_after, pure_grams_after, row_key
                       from trades order by id"""
                ).fetchall()
            ]
            providers = [
                dict(row)
                for row in conn.execute(
                    "select name, state, detail, failures, latency_ms, ts from providers order by name"
                ).fetchall()
            ]
        encoded = encode_snapshot({"ticks": ticks, "signals": signals, "trades": trades, "providers": providers})
        digest = snapshot_sha(encoded)
        created = datetime.now(timezone.utc).isoformat()
        with self._lock:
            conn = self._conn()
            row = conn.execute(
                """insert into backups
                   (created_at, sha256, tick_count, signal_count, trade_count, provider_count, body)
                   values (%s, %s, %s, %s, %s, %s, %s) returning id""",
                (created, digest, len(ticks), len(signals), len(trades), len(providers), encoded),
            ).fetchone()
            conn.execute(
                """delete from backups where id in (
                     select id from backups order by id desc offset %s
                   )""",
                (BACKUP_KEEP,),
            )
        self.integrity()
        return {"id": int(row["id"]), "sha256": digest, "ticks": len(ticks), "signals": len(signals), "trades": len(trades)}

    def maybe_backup(self, min_new_ticks: int = 60) -> dict[str, Any] | None:
        latest = self._latest_backup()
        if latest is not None and self.count_ticks() - int(latest["tick_count"]) < min_new_ticks:
            return None
        return self.backup()

    def restore(self, backup_id: int) -> dict[str, int]:
        with self._lock:
            row = self._conn().execute("select body, sha256 from backups where id = %s", (backup_id,)).fetchone()
        if row is None:
            raise LookupError(f"backup {backup_id} is missing")
        if snapshot_sha(row["body"]) != row["sha256"]:
            raise ValueError("backup checksum does not match")
        payload = decode_snapshot(row["body"])
        inserted = {"ticks": 0, "signals": 0, "trades": 0, "providers": 0}
        with self._lock:
            conn = self._conn()
            for tick in payload.get("ticks") or []:
                result = conn.execute(
                    """insert into ticks (ts, origin, payload, row_key) values (%s, %s, %s, %s)
                       on conflict (row_key) do nothing""",
                    (tick["ts"], tick["origin"], tick["payload"], tick["row_key"]),
                )
                inserted["ticks"] += result.rowcount
            for signal in payload.get("signals") or []:
                result = conn.execute(
                    """insert into signals (ts, action, edge_bps, confidence, body, row_key)
                       values (%s, %s, %s, %s, %s, %s) on conflict (row_key) do nothing""",
                    (signal["ts"], signal["action"], signal.get("edge_bps"), signal.get("confidence"), signal["body"], signal["row_key"]),
                )
                inserted["signals"] += result.rowcount
            for trade in payload.get("trades") or []:
                result = conn.execute(
                    """insert into trades
                       (ts, instrument, side, qty, price, fee_toman, notional_toman, cash_after, pure_grams_after, row_key)
                       values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                       on conflict (row_key) do nothing""",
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
                inserted["trades"] += result.rowcount
            for provider in payload.get("providers") or []:
                current = conn.execute("select ts from providers where name = %s", (provider["name"],)).fetchone()
                if current is not None and (current["ts"] or "") >= (provider.get("ts") or ""):
                    continue
                conn.execute(
                    """insert into providers (name, state, detail, failures, latency_ms, ts)
                       values (%s, %s, %s, %s, %s, %s)
                       on conflict (name) do update set
                         state = excluded.state, detail = excluded.detail, failures = excluded.failures,
                         latency_ms = excluded.latency_ms, ts = excluded.ts""",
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

    def _latest_backup(self):
        with self._lock:
            return self._conn().execute(
                "select id, created_at, tick_count, sha256 from backups order by id desc limit 1"
            ).fetchone()
