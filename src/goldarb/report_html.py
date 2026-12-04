"""Self-contained Persian RTL report. Charts are inline SVG and the font is embedded."""

from __future__ import annotations

import base64
import html
from pathlib import Path

from goldarb.backtest.metrics import deflated_sharpe, log_returns, max_drawdown, sharpe_ratio
from goldarb.calendar_fa import persian_digits

FONT = Path(__file__).resolve().parent / "web" / "static" / "vazirmatn.woff2"


def _polyline(values: list[float | None], width: int = 640, height: int = 180) -> str:
    clean = [(i, value) for i, value in enumerate(values) if value is not None]
    if len(clean) < 2:
        return '<text x="16" y="32" fill="#a39880">نقطه کافی نیست</text>'
    lo = min(value for _, value in clean)
    hi = max(value for _, value in clean)
    span = hi - lo or 1.0
    coords = []
    for i, value in clean:
        x = 16 + (width - 32) * (i / max(len(values) - 1, 1))
        y = 12 + (height - 24) * (1 - (value - lo) / span)
        coords.append(f"{x:.1f},{y:.1f}")
    return f'<polyline fill="none" stroke="#e6c36a" stroke-width="2" points="{" ".join(coords)}" />'


def _font_face() -> str:
    if not FONT.exists():
        return ""
    encoded = base64.b64encode(FONT.read_bytes()).decode("ascii")
    return (
        "@font-face { font-family: Vazirmatn; src: url(data:font/woff2;base64,"
        + encoded
        + ") format('woff2'); font-display: swap; }"
    )


def render_report(result, benchmarks: dict, trials: int, path: Path, title: str) -> None:
    returns = log_returns(result.gram_wealth_path)
    sharpe = sharpe_ratio(returns)
    dsr = deflated_sharpe(returns, trials)
    drawdown = max_drawdown(result.pure_grams)
    final_grams = result.pure_grams[-1] if result.pure_grams else 0.0
    rows = [
        ("گرم خالص پایانی", f"{final_grams:.6f}"),
        ("نقد پایانی، تومان", f"{result.portfolio.cash_toman:,.0f}"),
        ("تعداد معامله", str(len(result.fills))),
        ("شارپ ثروت گرمی", "ناموجود" if sharpe is None else f"{sharpe:.3f}"),
        ("شارپ تعدیل‌شده", "ناموجود" if dsr is None else f"{dsr:.3f}"),
        ("تعداد آزمون تعدیل", str(trials)),
        ("بیشترین افت گرم خالص", "ناموجود" if drawdown is None else f"{drawdown:.1%}"),
    ]
    labels = {"domestic 18k": "طلای ۱۸ عیار", "PAXG": "پکس‌گلد"}
    for name, bench in benchmarks.items():
        grams = bench.pure_grams[-1] if bench.pure_grams else 0.0
        rows.append((f"خرید و نگهداری {labels.get(name, name)}، گرم خالص", f"{grams:.6f}"))
    banner = ""
    if result.origin == "synthetic":
        banner = '<p class="banner">داده ساختگی. این مسیر تولید شده است و مشاهده بازار نیست.</p>'
    elif result.origin == "history":
        banner = '<p class="banner">بازپخش تاریخچه واقعی. پر شدن سفارش روی کندل بعد شبیه‌سازی شده و دفتر زنده نیست.</p>'
    table = "".join(
        f"<tr><th>{html.escape(key)}</th><td>{html.escape(persian_digits(value))}</td></tr>" for key, value in rows
    )
    document = f"""<!DOCTYPE html>
<html lang="fa" dir="rtl"><head><meta charset="utf-8"><title>{html.escape(title)}</title>
<style>
{_font_face()}
body {{ margin: 0; background: #12110e; color: #f3efe4; font: 15px/1.7 Vazirmatn, Tahoma, sans-serif; }}
main {{ max-width: 880px; margin: 0 auto; padding: 32px 20px 64px; }}
h1 {{ font-weight: 560; }}
.banner {{ background: #3a2a12; color: #f0d48a; padding: 10px 14px; border-radius: 8px; }}
table {{ width: 100%; border-collapse: collapse; margin: 18px 0 28px; }}
th, td {{ text-align: right; padding: 8px 0; border-bottom: 1px solid #3a3428; }}
svg {{ width: 100%; background: #1c1a16; border-radius: 12px; }}
p.note {{ color: #a39880; }}
</style></head><body><main>
<h1>گزارش گلدآرب</h1>
{banner}
<p class="note">هدف، انباشت گرم طلای خالص است. اختلاف قیمت، معامله بدون ریسک شمرده نمی‌شود.</p>
<table>{table}</table>
<h2>گرم خالص</h2>
<svg viewBox="0 0 640 180">{_polyline(result.pure_grams)}</svg>
<h2>ثروت گرمی به قیمت روز</h2>
<svg viewBox="0 0 640 180">{_polyline(result.gram_wealth_path)}</svg>
</main></body></html>"""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(document, encoding="utf-8")
