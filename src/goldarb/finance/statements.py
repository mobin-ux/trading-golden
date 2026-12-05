"""Turn stored ticks and fills into a book: assets, cash, profit, and the next decision.

Figures come only from rows already saved. Nothing here calls a market provider.
"""

from __future__ import annotations

from typing import Any

from goldarb.constants import OZ_GRAMS, PURITY_18K

HOLDINGS = (
    ("gold_18k", "گرم", "grams_18k", "gold_18k"),
    ("paxg", "اونس", "paxg_oz", "paxg_toman"),
    ("xaut", "اونس", "xaut_oz", "xaut_toman"),
)


def _num(value: Any) -> float | None:
    if value is None or value is False or value == "":
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if number != number or number in {float("inf"), float("-inf")}:
        return None
    return number


def _qty(row: dict[str, Any], key: str) -> float:
    return max(_num(row.get(key)) or 0.0, 0.0)


def _mark(row: dict[str, Any]) -> float | None:
    cash = _num(row.get("cash"))
    if cash is None:
        return None
    total = cash
    for _name, _unit, qty_key, price_key in HOLDINGS:
        qty = _qty(row, qty_key)
        if qty <= 0:
            continue
        price = _num(row.get(price_key))
        if price is None or price <= 0:
            return None
        total += qty * price
    return total


def _pure(row: dict[str, Any]) -> float:
    stored = _num(row.get("pure_grams"))
    if stored is not None:
        return stored
    return _qty(row, "grams_18k") * PURITY_18K + (_qty(row, "paxg_oz") + _qty(row, "xaut_oz")) * OZ_GRAMS


def _drawdown(levels: list[float]) -> float | None:
    peak = None
    worst = 0.0
    seen = False
    for level in levels:
        if level <= 0:
            continue
        seen = True
        peak = level if peak is None else max(peak, level)
        worst = min(worst, (level - peak) / peak)
    return worst if seen else None


def _change(start: float | None, end: float | None) -> tuple[float | None, float | None]:
    if start is None or end is None:
        return None, None
    delta = end - start
    if start == 0:
        return delta, None
    return delta, delta / start


def statements(ticks: list[dict[str, Any]], trades: list[dict[str, Any]]) -> dict[str, Any]:
    ordered = sorted(trades, key=lambda row: (str(row.get("ts") or ""), str(row.get("instrument") or "")))
    books = {name: {"qty": 0.0, "cost": 0.0} for name, *_rest in HOLDINGS}
    realized = 0.0
    fees = 0.0
    inflow = 0.0
    outflow = 0.0
    closes = 0
    wins = 0
    ledger: list[dict[str, Any]] = []
    for row in ordered:
        instrument = str(row.get("instrument") or "")
        side = str(row.get("side") or "")
        qty = _num(row.get("qty")) or 0.0
        notional = _num(row.get("notional_toman")) or 0.0
        fee = _num(row.get("fee_toman")) or 0.0
        if qty <= 0 or instrument not in books or side not in {"buy", "sell"}:
            continue
        fees += fee
        trade_realized = None
        if side == "buy":
            impact = -(notional + fee)
            outflow += notional + fee
            books[instrument]["qty"] += qty
            books[instrument]["cost"] += notional + fee
        else:
            impact = notional - fee
            inflow += max(impact, 0.0)
            book = books[instrument]
            matched = min(qty, book["qty"])
            average = book["cost"] / book["qty"] if book["qty"] > 1e-12 else 0.0
            cost_removed = average * matched
            if matched > 0:
                book["qty"] -= matched
                book["cost"] = max(0.0, book["cost"] - cost_removed)
            trade_realized = impact - cost_removed if matched >= qty - 1e-9 else None
            if trade_realized is not None:
                realized += trade_realized
                closes += 1
                if trade_realized > 0:
                    wins += 1
        ledger.append(
            {
                "ts": row.get("ts"),
                "instrument": instrument,
                "side": side,
                "qty": qty,
                "price": _num(row.get("price")),
                "notional_toman": notional,
                "fee_toman": fee,
                "cash_impact": impact,
                "cash_after": _num(row.get("cash_after")),
                "pure_grams_after": _num(row.get("pure_grams_after")),
                "realized_toman": trade_realized,
            }
        )

    latest = ticks[-1] if ticks else None
    first = ticks[0] if ticks else None
    wealth_now = _mark(latest) if latest else None
    wealth_then = _mark(first) if first else None
    gram_now = _num(latest.get("gram_wealth")) if latest else None
    gram_then = _num(first.get("gram_wealth")) if first else None
    toman_delta, toman_pct = _change(wealth_then, wealth_now)
    gram_delta, gram_pct = _change(gram_then, gram_now)
    levels = [value for value in (_num(row.get("gram_wealth")) for row in ticks) if value is not None and value > 0]

    assets = []
    unrealized = 0.0
    basis_complete = True
    if latest and wealth_now is not None and wealth_now > 0:
        cash = _num(latest.get("cash")) or 0.0
        assets.append(
            {
                "id": "cash",
                "qty": cash,
                "unit": "تومان",
                "price": 1.0,
                "value": cash,
                "cost": cash,
                "unrealized": 0.0,
                "weight": cash / wealth_now,
            }
        )
        for name, unit, qty_key, price_key in HOLDINGS:
            qty = _qty(latest, qty_key)
            price = _num(latest.get(price_key))
            value = qty * price if price is not None and price > 0 else None
            book = books[name]
            matched = abs(book["qty"] - qty) <= max(1e-6, qty * 1e-4)
            if qty > 0 and not matched:
                basis_complete = False
            cost = book["cost"] if matched else None
            gain = None if cost is None or value is None else value - cost
            if gain is not None:
                unrealized += gain
            assets.append(
                {
                    "id": name,
                    "qty": qty,
                    "unit": unit,
                    "price": price,
                    "value": value,
                    "cost": cost,
                    "unrealized": gain,
                    "weight": (value / wealth_now) if value is not None else None,
                }
            )
    elif latest:
        basis_complete = False

    allocation = latest.get("allocation") if latest else None
    steps = []
    if isinstance(allocation, list) and latest:
        current = {
            "gold_18k": next((row["value"] for row in assets if row["id"] == "gold_18k"), 0.0) or 0.0,
            "intl": sum((row["value"] or 0.0) for row in assets if row["id"] in {"paxg", "xaut"}),
            "usdt": 0.0,
            "irt": _num(latest.get("cash")) or 0.0,
            "reserve": 0.0,
        }
        for row in allocation:
            if not isinstance(row, dict):
                continue
            action = str(row.get("action") or "")
            if action not in {"buy", "sell"}:
                continue
            bucket = str(row.get("bucket") or "")
            target = _num(row.get("amount_toman")) or 0.0
            now = current.get(bucket, 0.0)
            steps.append(
                {
                    "bucket": bucket,
                    "action": action,
                    "target_toman": target,
                    "now_toman": now,
                    "gap_toman": target - now,
                    "reason": row.get("reason") or "",
                }
            )

    return {
        "ready": bool(ticks),
        "wealth": {
            "toman": wealth_now,
            "pure_grams": _pure(latest) if latest else None,
            "gram_wealth": gram_now,
            "cash": _num(latest.get("cash")) if latest else None,
        },
        "opening": {
            "toman": wealth_then,
            "pure_grams": _pure(first) if first else None,
            "gram_wealth": gram_then,
            "cash": _num(first.get("cash")) if first else None,
        },
        "change": {
            "toman": toman_delta,
            "toman_pct": toman_pct,
            "gram_wealth": gram_delta,
            "gram_wealth_pct": gram_pct,
        },
        "pnl": {
            "realized_toman": realized,
            "unrealized_toman": unrealized if basis_complete and latest else None,
            "fees_toman": fees,
            "basis_complete": basis_complete,
        },
        "cashflow": {
            "opening_cash": _num(first.get("cash")) if first else None,
            "closing_cash": _num(latest.get("cash")) if latest else None,
            "inflow": inflow,
            "outflow": outflow,
            "fees": fees,
            "net_trades": inflow - outflow,
            "entries": list(reversed(ledger[-80:])),
        },
        "assets": assets,
        "performance": {
            "ticks": len(ticks),
            "trades": len(ledger),
            "buys": sum(1 for row in ledger if row["side"] == "buy"),
            "sells": sum(1 for row in ledger if row["side"] == "sell"),
            "closes": closes,
            "win_rate": (wins / closes) if closes else None,
            "max_drawdown": _drawdown(levels),
            "fees_toman": fees,
        },
        "decision": {
            "action": latest.get("signal_action") if latest else None,
            "killed": bool(latest.get("killed")) if latest else False,
            "steps": steps,
        },
        "ledger": list(reversed(ledger[-80:])),
    }
