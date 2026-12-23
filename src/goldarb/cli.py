"""Command line: run, fetch-once, analyze, backtest, walkforward, download-history, report."""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from dataclasses import replace
from pathlib import Path

import uvicorn

from goldarb.backtest.engine import run_backtest, run_benchmark
from goldarb.backtest.metrics import deflated_sharpe, log_returns, max_drawdown, sharpe_ratio
from goldarb.backtest.synthetic import SYNTHETIC_BANNER, generate_synthetic
from goldarb.backtest.walkforward import walk_forward
from goldarb.config import Settings, load_settings
from goldarb.history.download import align_history, download_nobitex, download_tgju, download_yahoo
from goldarb.logging_setup import configure_logging, log_event
from goldarb.models import dumps_signal
from goldarb.report_html import render_report
from goldarb.analytics.features import features_at
from goldarb.analytics.scan import scan
from goldarb.observe import observation_from_payload
from goldarb.session import Session, persist_backtest
from goldarb.storage import open_repository
from goldarb.storage.sqlite_repo import Repository
from goldarb.web.app import create_app

import logging

log = logging.getLogger("goldarb.cli")


def _settings(db: str | None) -> Settings:
    settings = load_settings()
    if db:
        settings = replace(settings, db_path=db)
    return settings


def _bars(args, settings: Settings):
    if getattr(args, "history", None):
        return align_history(Path(args.history))
    if getattr(args, "synthetic", False):
        return generate_synthetic(n=args.bars, seed=args.seed)
    print(
        "داده ساختگی در مسیر عملیاتی ساخته نمی‌شود. تاریخچه واقعی را با download-history بگیرید، یا عمداً --synthetic بدهید.",
        file=sys.stderr,
    )
    return None


def _print_backtest(result, settings: Settings, trials: int) -> None:
    returns = log_returns(result.gram_wealth_path)
    sharpe = sharpe_ratio(returns)
    dsr = deflated_sharpe(returns, trials)
    drawdown = max_drawdown(result.pure_grams)
    if result.origin == "synthetic":
        print(SYNTHETIC_BANNER)
    print(f"bars {len(result.bars)}  fills {len(result.fills)}")
    print(f"pure grams {result.portfolio.pure_grams():.6f}  cash {result.portfolio.cash_toman:,.0f} Toman")
    print(f"gram-wealth sharpe {sharpe if sharpe is None else round(sharpe, 3)}")
    print(f"deflated sharpe {dsr if dsr is None else round(dsr, 3)} over {trials} trials")
    print(f"max pure-gram drawdown {drawdown if drawdown is None else round(drawdown, 4)}")
    domestic = run_benchmark(result.bars, settings, "gold_18k")
    paxg = run_benchmark(result.bars, settings, "paxg")
    print(f"buy-and-hold domestic pure grams {domestic.portfolio.pure_grams():.6f}")
    print(f"buy-and-hold paxg pure grams {paxg.portfolio.pure_grams():.6f}")


def _portfolio_from_tick(settings: Settings, row: dict | None):
    from goldarb.models import Portfolio

    if not row:
        return Portfolio(cash_toman=float(settings.cash_toman))
    cash = row.get("cash")
    return Portfolio(
        cash_toman=float(settings.cash_toman if cash is None else cash),
        grams_18k=float(row.get("grams_18k") or 0),
        paxg_oz=float(row.get("paxg_oz") or 0),
        xaut_oz=float(row.get("xaut_oz") or 0),
        killed=bool(row.get("killed")),
    )


def cmd_analyze(args) -> int:
    """Print the live venue ranking and the after-cost switch. Does not fill."""
    settings = _settings(args.db)
    configure_logging(settings.log_level)
    repo = open_repository(settings.db_path)
    if args.stored:
        rows = repo.ticks(max(2, int(settings.strategy.get("confirm_bars") or 1)))
        if not rows:
            print("no stored tick", file=sys.stderr)
            return 2
        history = [observation_from_payload(row) for row in rows]
        obs = history[-1]
        feat = features_at(history, settings.strategy)
        report = scan(obs, _portfolio_from_tick(settings, rows[-1]), settings, feat, history)
    else:
        session = Session(settings, repo)
        result = asyncio.run(session.fetch_once())
        report = scan(
            result["observation"],
            session.portfolio,
            settings,
            result["features"],
            session.history,
        )
        report["signal"] = dumps_signal(result["signal"])
        report["note"] = "analyze stores an advisory tick. It does not fill."
    print(json.dumps(report, indent=2, default=str))
    return 0


def cmd_fetch_once(args) -> int:
    settings = _settings(args.db)
    configure_logging(settings.log_level)
    repo = open_repository(settings.db_path)
    session = Session(settings, repo)
    result = asyncio.run(session.fetch_once())
    signal = result["signal"]
    feat = result["features"]
    obs = result["observation"]
    health = {
        name: {"state": status.state, "detail": status.detail, "latency_ms": status.latency_ms}
        for name, status in result["health"].items()
    }
    print(
        json.dumps(
            {
                "gold_18k_toman": obs.gold_18k,
                "usd_free_toman": obs.usd_free,
                "usdt_toman": obs.usdt,
                "xau_usd": obs.xau_usd,
                "paxg_toman": obs.paxg_toman,
                "xaut_toman": obs.xaut_toman,
                "fair_18k_free": feat.fair_18k_free,
                "cross_spread": feat.x,
                "z": feat.z,
                "quality": obs.quality,
                "signal": dumps_signal(signal),
                "providers": health,
                "note": "fetch-once stores an advisory signal. It does not fill.",
            },
            indent=2,
            default=str,
        )
    )
    return 0


async def _serve(settings: Settings, serve_only: bool) -> None:
    repo = open_repository(settings.db_path)
    session = Session(settings, repo)
    app = create_app(repo)
    config = uvicorn.Config(app, host=settings.host, port=settings.port, log_level=settings.log_level.lower())
    server = uvicorn.Server(config)

    async def loop() -> None:
        log_event(log, "paper loop started", refresh_seconds=settings.refresh_seconds, cash_toman=settings.cash_toman)
        while not server.should_exit:
            try:
                await session.step()
            except Exception:
                log.exception("tick failed")
            await asyncio.sleep(settings.refresh_seconds)

    if serve_only:
        await server.serve()
        return
    await asyncio.gather(server.serve(), loop())


def cmd_run(args) -> int:
    settings = _settings(args.db)
    configure_logging(settings.log_level)
    asyncio.run(_serve(settings, args.serve_only))
    return 0


def cmd_backtest(args) -> int:
    settings = _settings(args.db)
    configure_logging(settings.log_level)
    bars = _bars(args, settings)
    if not bars:
        return 2
    result = run_backtest(bars, settings)
    _print_backtest(result, settings, trials=1)
    if args.db:
        persist_backtest(Repository(settings.db_path), result, settings)
        print(f"wrote {settings.db_path}")
    return 0


def cmd_walkforward(args) -> int:
    settings = _settings(None)
    bars = _bars(args, settings)
    if not bars:
        return 2
    report = walk_forward(bars, settings, train=args.train, test=args.test)
    print(f"folds {len(report.folds)}  trials per fold {report.trials}")
    print(f"out-of-sample gram-wealth sharpe {report.sharpe}")
    print(f"deflated sharpe {report.deflated}")
    for fold in report.folds:
        grams = fold.result.portfolio.pure_grams()
        print(
            f"test {fold.test_start}:{fold.test_end} grams {grams:.6f} "
            f"domestic {fold.domestic_grams:.6f} paxg {fold.paxg_grams:.6f} params {fold.params}"
        )
    return 0


def cmd_download(args) -> int:
    settings = load_settings()
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    written = download_tgju(settings, out)
    print("tgju", {name: str(path) for name, path in written.items()})
    status = download_nobitex(settings, out)
    print("nobitex", status)
    try:
        path = download_yahoo(settings, out)
        print("yahoo", path)
    except Exception as exc:
        print(f"yahoo error: {exc.__class__.__name__}")
    try:
        bars = align_history(out)
        print(f"aligned {len(bars)} daily bars, origin {bars[0].origin if bars else 'none'}")
    except FileNotFoundError as exc:
        print(exc)
        return 1
    return 0


def cmd_report(args) -> int:
    settings = _settings(None)
    bars = _bars(args, settings)
    if not bars:
        return 2
    result = run_backtest(bars, settings)
    benchmarks = {
        "domestic 18k": run_benchmark(bars, settings, "gold_18k"),
        "PAXG": run_benchmark(bars, settings, "paxg"),
    }
    render_report(result, benchmarks, trials=1, path=Path(args.out), title="goldarb report")
    print(args.out)
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="goldarb", description="Paper gold relative-value monitor, scored in pure grams.")
    sub = parser.add_subparsers(dest="cmd", required=True)

    run = sub.add_parser("run", help="Refresh quotes, paper-trade, and serve the dashboard.")
    run.add_argument("--db", default=None)
    run.add_argument("--serve-only", action="store_true", help="Serve the dashboard without fetching.")
    run.set_defaults(func=cmd_run)

    once = sub.add_parser("fetch-once", help="Fetch one snapshot and store an advisory signal. No fill.")
    once.add_argument("--db", default=None)
    once.set_defaults(func=cmd_fetch_once)

    analyze = sub.add_parser("analyze", help="Rank the traded gold venues and print the after-cost switch. No fill.")
    analyze.add_argument("--db", default=None)
    analyze.add_argument("--stored", action="store_true", help="Use the last stored tick instead of fetching.")
    analyze.set_defaults(func=cmd_analyze)

    backtest = sub.add_parser("backtest", help="Event-driven paper backtest.")
    backtest.add_argument("--history", default=None, help="Directory of downloaded daily CSVs.")
    backtest.add_argument("--bars", type=int, default=240)
    backtest.add_argument("--seed", type=int, default=7)
    backtest.add_argument("--db", default=None, help="Persist the path so the dashboard can show it.")
    backtest.add_argument("--synthetic", action="store_true", help="Labelled generated path. Not for production.")
    backtest.set_defaults(func=cmd_backtest)

    walk = sub.add_parser("walkforward", help="Walk-forward selection. Prints the test windows only.")
    walk.add_argument("--history", default=None)
    walk.add_argument("--bars", type=int, default=240)
    walk.add_argument("--seed", type=int, default=7)
    walk.add_argument("--train", type=int, default=120)
    walk.add_argument("--test", type=int, default=40)
    walk.add_argument("--synthetic", action="store_true", help="Labelled generated path. Not for production.")
    walk.set_defaults(func=cmd_walkforward)

    download = sub.add_parser("download-history", help="Download tgju, Nobitex, and Yahoo daily history.")
    download.add_argument("--out", default="data/history")
    download.set_defaults(func=cmd_download)

    report = sub.add_parser("report", help="Write a self-contained HTML report.")
    report.add_argument("--history", default=None)
    report.add_argument("--bars", type=int, default=240)
    report.add_argument("--seed", type=int, default=7)
    report.add_argument("--out", default="data/report.html")
    report.add_argument("--synthetic", action="store_true", help="Labelled generated path. Not for production.")
    report.set_defaults(func=cmd_report)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
