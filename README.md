# goldarb

Paper monitor for Iranian and international gold. It prints BUY, SELL, HOLD, and WAIT signals and fills them on the next tick. The score is accumulated **pure gold grams**, starting from 1,000,000 Toman and no metal. A gap between Tehran and a token is not treated as a risk-free trade.

## What it watches

Domestic 18k gram, Emami, mesghal, and the free-market dollar come from TGJU. Taban Gohar adds another 18k gram print: the live value its page writes into `#gram18_price_now`. BrsApi and Navasan are optional keyed fallbacks. Tradeable legs come from the Nobitex public books for PAXGIRT, XAUTIRT, and PAXGUSDT. USDTIRT's order book is often blocked, so the USDT price falls back to Nobitex market stats. XAU/USD is the spot metal: Swissquote's public quote first, then the public gold-api.com spot print when it agrees, with GoldAPI and Metals.dev when their keys are set. A token price is never copied into the spot. Yahoo gold futures is shown only when every spot source is missing, and it is labelled as futures so it does not open a new trade.

Rial quotes are stored as Toman (Rial / 10). Dollar quotes stay in dollars. One troy ounce is 31.1034768 g, 18k is 0.750 fine, and an 18k gram is a mesghal divided by 4.3318.

## Install

```bash
python -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
cp .env.example .env   # optional keys: BRSAPI_KEY, NAVASAN_KEY, GOLDAPI_KEY, METALS_DEV_KEY
```

`tzdata` is installed so `Asia/Tehran` works on Windows. Missing keys skip that provider. They are never written to the logs.

## Commands

```bash
goldarb fetch-once                  # one snapshot, advisory signal, no fill
goldarb analyze                     # rank the traded venues and print the after-cost switch, no fill
goldarb analyze --stored            # same ranking from the last stored tick
goldarb run                         # refresh every 30s, paper-trade, serve the dashboard
goldarb run --serve-only            # dashboard only
goldarb download-history --out data/history
goldarb backtest --history data/history --db data/goldarb.sqlite
goldarb backtest --synthetic --bars 240 --db data/goldarb.sqlite   # labelled generated path, not for production
goldarb walkforward --synthetic --bars 240
goldarb report --synthetic --out data/report.html
```

Live ticks, signals, trades, and provider status are stored outside the application files. When the host sets `DATABASE_URL`, that Postgres database is used and deploys only add tables. Otherwise the file at `data/goldarb.sqlite` is used. Snapshots sit in a `backups` table, old snapshots are pruned, and a restore inserts missing rows without deleting newer ones. The dashboard is at `http://127.0.0.1:8000` and is Persian, right to left, with Vazirmatn vendored next to Chart.js. It shows the 18k gram, the toman USDT rate, spot gold in dollars, the Nobitex token price in USDT, and a capital split that sums to the whole book. Neither file is loaded from a CDN. It shows where the metal sits, whether the Tehran session is open, and the quality of the quotes that form the spread. A missing Emami print or the unused token does not zero that score. A generated or historical book shows a banner so it is not mistaken for a live quote. `backtest`, `walkforward`, and `report` refuse to invent prices unless `--synthetic` is passed.

`fetch-once` does not queue a fill. `run` fills the previous signal on the arrival book of the next refresh.

## Strategy

Every refresh runs the same market scan the `analyze` command prints. It ranks Tehran 18k, PAXG, and XAUT by executable cost per pure gram, prices each switch after fees and the spread, and checks session, quote quality, USDT gap, book depth, and confirmation. A switch happens only after the same cheaper gram clears fees, the spread, a slippage allowance, and the gram margin on consecutive ticks. A Nobitex book is the fill price, so a single-source token quote with visible size does not raise the band by itself. A degraded domestic quote, a wide USDT gap versus the free dollar, and a spread that is still widening do raise that band. A token gap that points the other way from spot gold, while USDT is away from the free dollar, is treated as a dollar-leg event and is not traded. A visible book with no size on the needed side is not treated as fillable. The short z-score is context. A slower level fit keeps a session-long bubble from looking ordinary. If Tehran is the cheaper gram but the session is closed, cash waits instead of buying the richer token, and a held token stays until the switch can fill. Fills walk the next tick's book. Tehran hours default to Saturday–Wednesday, 11:00–18:00 Asia/Tehran. The live loop uses that scan on every price update and queues the paper trade when the scan clears.

1,000,000 Toman cannot buy one gram at current prices or 0.001 oz of PAXG. Paper minimums are therefore small (`min_gram_18k` 0.0001, `min_oz` 1e-5). Set `costs.enforce_exchange_minimums` to true to refuse those sizes.

## Backtest

The backtest calls the same feature and decision code as the live loop. Walk-forward chooses parameters on a train window and reports only the following test window, including a deflated Sharpe against the size of the search. Benchmarks are buy-and-hold domestic 18k and buy-and-hold PAXG. `download-history` pulls TGJU daily, Nobitex UDF, and Yahoo. USDT history may be missing when Cloudflare blocks that symbol; the spread still uses PAXGIRT. If those downloads fail, `--bars` builds a clearly labelled synthetic path.

## Tests

```bash
pytest
pytest -m live    # hits TGJU, Nobitex, Swissquote, and Binance Vision
```

The default run does not touch the network.

## Configuration

`config/default.yaml` holds refresh, session hours, costs, sanity ranges, and the strategy. `config/symbols.yaml` maps provider fields. Secrets stay in the environment. SQLite uses WAL behind `Repository`; the tables are ordinary enough to move to Postgres later.

This environment snapshot was built when the repository only contained the README. A later agent boot from that snapshot still needs `pip install -e ".[dev]"` before `goldarb` runs.
