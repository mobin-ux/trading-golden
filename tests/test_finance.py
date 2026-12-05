from goldarb.finance.statements import statements


def _tick(**fields):
    base = {
        "ts": "2026-12-04T12:00:00+00:00",
        "cash": 1_000_000,
        "grams_18k": 0,
        "paxg_oz": 0,
        "xaut_oz": 0,
        "gold_18k": 20_000_000,
        "paxg_toman": 0,
        "xaut_toman": 0,
        "pure_grams": 0,
        "gram_wealth": 10,
        "signal_action": "WAIT",
        "allocation": [],
    }
    base.update(fields)
    return base


def test_empty_book_has_no_figures():
    book = statements([], [])
    assert book["ready"] is False
    assert book["wealth"]["toman"] is None
    assert book["ledger"] == []
    assert book["pnl"]["realized_toman"] == 0


def test_a_marked_purchase_shows_unrealized_gain_and_the_fee():
    opening = _tick()
    marked = _tick(
        ts="2026-12-04T13:00:00+00:00",
        cash=799_200,
        grams_18k=0.01,
        pure_grams=0.0075,
        gold_18k=22_000_000,
        gram_wealth=10.2,
        signal_action="HOLD",
    )
    trade = {
        "ts": "2026-12-04T12:30:00+00:00",
        "instrument": "gold_18k",
        "side": "buy",
        "qty": 0.01,
        "price": 20_000_000,
        "notional_toman": 200_000,
        "fee_toman": 800,
        "cash_after": 799_200,
        "pure_grams_after": 0.0075,
    }
    book = statements([opening, marked], [trade])
    assert book["wealth"]["toman"] == 1_019_200
    assert book["change"]["toman"] == 19_200
    assert book["pnl"]["realized_toman"] == 0
    assert book["pnl"]["unrealized_toman"] == 19_200
    assert book["pnl"]["fees_toman"] == 800
    assert book["pnl"]["basis_complete"] is True
    assert book["cashflow"]["outflow"] == 200_800
    assert book["cashflow"]["net_trades"] == -200_800
    gold = next(row for row in book["assets"] if row["id"] == "gold_18k")
    assert gold["value"] == 220_000
    assert gold["cost"] == 200_800
    assert book["performance"]["max_drawdown"] == 0


def test_closing_a_purchase_realizes_the_gain_and_a_drawdown():
    ticks = [
        _tick(gram_wealth=10),
        _tick(ts="2026-12-04T13:00:00+00:00", gram_wealth=12, cash=799_200, grams_18k=0.01, gold_18k=22_000_000),
        _tick(ts="2026-12-04T14:00:00+00:00", gram_wealth=9, cash=1_018_320, grams_18k=0, gold_18k=22_000_000),
    ]
    trades = [
        {
            "ts": "2026-12-04T12:30:00+00:00",
            "instrument": "gold_18k",
            "side": "buy",
            "qty": 0.01,
            "price": 20_000_000,
            "notional_toman": 200_000,
            "fee_toman": 800,
            "cash_after": 799_200,
            "pure_grams_after": 0.0075,
        },
        {
            "ts": "2026-12-04T13:30:00+00:00",
            "instrument": "gold_18k",
            "side": "sell",
            "qty": 0.01,
            "price": 22_000_000,
            "notional_toman": 220_000,
            "fee_toman": 880,
            "cash_after": 1_018_320,
            "pure_grams_after": 0,
        },
    ]
    book = statements(ticks, trades)
    assert book["pnl"]["realized_toman"] == 18_320
    assert book["pnl"]["unrealized_toman"] == 0
    assert book["pnl"]["fees_toman"] == 1_680
    assert book["cashflow"]["inflow"] == 219_120
    assert book["cashflow"]["outflow"] == 200_800
    assert book["performance"]["win_rate"] == 1
    assert book["performance"]["max_drawdown"] == (9 - 12) / 12
    assert book["ledger"][0]["side"] == "sell"
    assert book["decision"]["steps"] == []


def test_a_target_gap_becomes_a_decision_step():
    tick = _tick(
        cash=1_000_000,
        allocation=[{"bucket": "gold_18k", "action": "buy", "amount_toman": 400_000, "reason": "buy the 18k gram"}],
        signal_action="BUY",
    )
    book = statements([tick], [])
    step = book["decision"]["steps"][0]
    assert step["action"] == "buy"
    assert step["gap_toman"] == 400_000
    assert book["decision"]["action"] == "BUY"
