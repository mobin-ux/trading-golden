"""Download daily history from tgju, Nobitex UDF, and Yahoo."""

from __future__ import annotations

import csv
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx

from goldarb.config import Settings
from goldarb.numbers import to_toman
from goldarb.observe import Bar
from goldarb.parsers.nobitex import parse_nobitex_udf
from goldarb.parsers.tgju import parse_tgju_history
from goldarb.parsers.xau import parse_yahoo_history

TEHRAN = ZoneInfo("Asia/Tehran")


def _client() -> httpx.Client:
    return httpx.Client(timeout=30, follow_redirects=True, headers={"User-Agent": "goldarb/0.1", "Accept": "application/json"})


def _write(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if not rows:
        path.write_text("", encoding="utf-8")
        return
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0].keys()))
        writer.writeheader()
        writer.writerows(rows)


def download_tgju(settings: Settings, out_dir: Path, symbols: tuple[str, ...] = ("geram18", "mesghal", "sekee", "price_dollar_rl", "ons")) -> dict[str, Path]:
    written: dict[str, Path] = {}
    spec = settings.symbols["tgju_history"]
    url = settings.history["tgju_url"]
    with _client() as client:
        for symbol in symbols:
            response = client.get(url.format(symbol=symbol))
            response.raise_for_status()
            unit = spec[symbol]["unit"]
            rows = []
            for item in parse_tgju_history(response.json()):
                close = item["close"]
                if close is None:
                    continue
                value = close if unit == "usd" else to_toman(close, unit)
                rows.append({"date": item["date"].replace("/", "-"), "close": value, "unit": "USD" if unit == "usd" else "TOMAN"})
            path = out_dir / f"tgju_{symbol}.csv"
            _write(path, rows)
            written[symbol] = path
    return written


def download_nobitex(settings: Settings, out_dir: Path, symbols: tuple[str, ...] = ("PAXGIRT", "XAUTIRT", "PAXGUSDT", "USDTIRT"), days: int = 400) -> dict[str, str]:
    """Returns symbol → 'ok' or an error string. USDTIRT is often blocked by Cloudflare."""
    end = int(datetime.now(timezone.utc).timestamp())
    start = int((datetime.now(timezone.utc) - timedelta(days=days)).timestamp())
    unit = settings.symbols.get("nobitex_udf_unit", "toman")
    status: dict[str, str] = {}
    with _client() as client:
        for symbol in symbols:
            url = settings.history["nobitex_udf"]
            try:
                response = client.get(url, params={"symbol": symbol, "resolution": "D", "from": start, "to": end})
                response.raise_for_status()
                payload = response.json()
            except Exception as exc:
                status[symbol] = f"error: {exc.__class__.__name__}"
                continue
            rows = []
            for item in parse_nobitex_udf(payload, unit="usd" if symbol.endswith("USDT") else unit):
                rows.append({"date": item["ts"].astimezone(TEHRAN).date().isoformat(), "close": item["close"], "volume": item["volume"]})
            if not rows:
                status[symbol] = "error: empty"
                continue
            _write(out_dir / f"nobitex_{symbol}.csv", rows)
            status[symbol] = "ok"
    return status


def download_yahoo(settings: Settings, out_dir: Path) -> Path:
    with _client() as client:
        response = client.get(settings.history["yahoo_chart"], headers={"User-Agent": "Mozilla/5.0 goldarb/0.1"})
        response.raise_for_status()
        rows = [
            {"date": item["ts"].astimezone(TEHRAN).date().isoformat(), "close": item["close"], "basis": "futures"}
            for item in parse_yahoo_history(response.json())
        ]
    path = out_dir / "yahoo_gcf.csv"
    _write(path, rows)
    return path


def _load_csv(path: Path) -> dict[str, float]:
    out: dict[str, float] = {}
    if not path.exists() or path.stat().st_size == 0:
        return out
    with path.open(encoding="utf-8") as handle:
        for row in csv.DictReader(handle):
            try:
                out[row["date"][:10]] = float(row["close"])
            except (KeyError, TypeError, ValueError):
                continue
    return out


def align_history(out_dir: Path) -> list[Bar]:
    """Inner-join the daily files that exist. USDT is optional."""
    gold = _load_csv(out_dir / "tgju_geram18.csv")
    usd = _load_csv(out_dir / "tgju_price_dollar_rl.csv")
    xau = _load_csv(out_dir / "tgju_ons.csv")
    paxg = _load_csv(out_dir / "nobitex_PAXGIRT.csv")
    required = [gold, usd, xau, paxg]
    if any(not item for item in required):
        missing = [
            name
            for name, item in (
                ("tgju_geram18", gold),
                ("tgju_price_dollar_rl", usd),
                ("tgju_ons", xau),
                ("nobitex_PAXGIRT", paxg),
            )
            if not item
        ]
        raise FileNotFoundError("need daily files before align: " + ", ".join(missing))
    emami = _load_csv(out_dir / "tgju_sekee.csv")
    mesghal = _load_csv(out_dir / "tgju_mesghal.csv")
    xaut = _load_csv(out_dir / "nobitex_XAUTIRT.csv")
    paxg_usdt = _load_csv(out_dir / "nobitex_PAXGUSDT.csv")
    usdt = _load_csv(out_dir / "nobitex_USDTIRT.csv")
    dates = sorted(set(gold) & set(usd) & set(xau) & set(paxg))
    bars: list[Bar] = []
    for day in dates:
        stamp = datetime.fromisoformat(day).replace(hour=12, tzinfo=TEHRAN)
        bars.append(
            Bar(
                ts=stamp,
                gold_18k=gold[day],
                usd_free=usd[day],
                usdt=usdt.get(day),
                xau_usd=xau[day],
                paxg_toman=paxg[day],
                xaut_toman=xaut.get(day),
                emami=emami.get(day),
                mesghal=mesghal.get(day),
                paxg_usdt=paxg_usdt.get(day),
                synthetic=False,
                bar_seconds=86400,
                origin="history",
            )
        )
    return bars
