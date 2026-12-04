"""Self-contained HTML report. Charts are inline SVG so the file opens without a CDN."""

from __future__ import annotations

import html
from pathlib import Path

from goldarb.backtest.metrics import deflated_sharpe, log_returns, max_drawdown, sharpe_ratio


def _polyline(values: list[float | None], width: int = 640, height: int = 180) -> str:
    clean = [(i, value) for i, value in enumerate(values) if value is not None]
    if len(clean) < 2:
        return '<text x="16" y="32" fill="#a39880">not enough points</text>'
    lo = min(value for _, value in clean)
    hi = max(value for _, value in clean)
    span = hi - lo or 1.0
    coords = []
    for i, value in clean:
        x = 16 + (width - 32) * (i / max(len(values) - 1, 1))
        y = 12 + (height - 24) * (1 - (value - lo) / span)
        coords.append(f"{x:.1f},{y:.1f}")
    return f'<polyline fill="none" stroke="#e6c36a" stroke-width="2" points="{" ".join(coords)}" />'


def render_report(result, benchmarks: dict, trials: int, path: Path, title: str) -> None:
    returns = log_returns(result.gram_wealth_path)
    sharpe = sharpe_ratio(returns)
    dsr = deflated_sharpe(returns, trials)
    drawdown = max_drawdown(result.pure_grams)
    final_grams = result.pure_grams[-1] if result.pure_grams else 0.0
    rows = []
    rows.append(("Final pure grams", f"{final_grams:.6f}"))
    rows.append(("Final cash, Toman", f"{result.portfolio.cash_toman:,.0f}"))
    rows.append(("Trades", str(len(result.fills))))
    rows.append(("Gram-wealth Sharpe", "n/a" if sharpe is None else f"{sharpe:.3f}"))
    rows.append(("Deflated Sharpe", "n/a" if dsr is None else f"{dsr:.3f}"))
    rows.append(("Trials deflated against", str(trials)))
    rows.append(("Max pure-gram drawdown", "n/a" if drawdown is None else f"{drawdown:.1%}"))
    for name, bench in benchmarks.items():
        grams = bench.pure_grams[-1] if bench.pure_grams else 0.0
        rows.append((f"Buy-and-hold {name} pure grams", f"{grams:.6f}"))
    banner = ""
    if result.origin == "synthetic":
        banner = '<p class="banner">SYNTHETIC DATA. These paths were generated, not observed.</p>'
    table = "".join(f"<tr><th>{html.escape(key)}</th><td>{html.escape(value)}</td></tr>" for key, value in rows)
    chart = _polyline(result.pure_grams)
    wealth = _polyline(result.gram_wealth_path)
    document = f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><title>{html.escape(title)}</title>
<style>
body {{ margin: 0; background: #12110e; color: #f3efe4; font: 15px/1.45 "Segoe UI", sans-serif; }}
main {{ max-width: 880px; margin: 0 auto; padding: 32px 20px 64px; }}
h1 {{ font-weight: 560; letter-spacing: -0.03em; }}
.banner {{ background: #3a2a12; color: #f0d48a; padding: 10px 14px; border-radius: 8px; }}
table {{ width: 100%; border-collapse: collapse; margin: 18px 0 28px; }}
th, td {{ text-align: left; padding: 8px 0; border-bottom: 1px solid #3a3428; }}
svg {{ width: 100%; background: #1c1a16; border-radius: 12px; }}
p.note {{ color: #a39880; }}
</style></head><body><main>
<h1>{html.escape(title)}</h1>
{banner}
<p class="note">The objective is accumulated pure gold grams. A price gap is not treated as risk-free.</p>
<table>{table}</table>
<h2>Pure grams</h2>
<svg viewBox="0 0 640 180">{chart}</svg>
<h2>Mark-to-market gram wealth</h2>
<svg viewBox="0 0 640 180">{wealth}</svg>
</main></body></html>"""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(document, encoding="utf-8")
