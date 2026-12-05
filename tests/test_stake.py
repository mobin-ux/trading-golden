"""The paper stake, its locked starting weight, and the period report."""

from datetime import datetime, timedelta, timezone

from goldarb.finance.periods import period_changes
from goldarb.models import Fill, Leg, Observation, Signal
from goldarb.session import Session
from goldarb.storage.sqlite_repo import Repository

ASOF = datetime(2026, 6, 6, 12, tzinfo=timezone.utc)


def test_periods_use_a_prior_mark_and_fall_back_to_the_initial_weight():
    today = datetime(2026, 6, 6, tzinfo=timezone.utc)
    marks = [
        {"day": "2026-05-27", "gram_wealth": 10.0},
        {"day": "2026-06-05", "gram_wealth": 10.5},
    ]
    rows = {row["key"]: row for row in period_changes(marks, 11.0, 9.0, today)}
    assert rows["day"]["complete"] is True
    assert rows["day"]["start_gram"] == 10.5
    assert rows["day"]["delta"] == 0.5
    assert rows["week"]["complete"] is True
    assert rows["week"]["start_gram"] == 10.0
    assert rows["year"]["complete"] is False
    assert rows["year"]["start_gram"] == 9.0
    assert rows["year"]["delta"] == 2.0


def test_the_stake_is_placed_once_and_the_initial_weight_stays_put(settings, tmp_path):
    repo = Repository(tmp_path / "book.sqlite")
    session = Session(settings, repo)
    assert session.portfolio.cash_toman == 100_000_000
    obs = Observation(ts=ASOF, gold_18k=26_000_000, in_tehran_hours=True, quality={"gold_18k": "good"})
    session._lock_initial(obs)
    locked = repo.get_mandate()["initial_pure_grams"]
    assert locked == 100_000_000 / (26_000_000 / 0.75)
    session._lock_initial(obs)
    assert repo.get_mandate()["initial_pure_grams"] == locked

    repo.save_tick(ASOF, "live", {"cash": 40_000_000, "grams_18k": 1, "paxg_oz": 0, "xaut_oz": 0})
    again = Session(settings, repo)
    assert again.portfolio.cash_toman == 40_000_000
    assert again.portfolio.grams_18k == 1
    assert again.repo.get_mandate()["initial_pure_grams"] == locked


def test_a_restart_keeps_the_unfilled_paper_order(settings, tmp_path):
    repo = Repository(tmp_path / "orders.sqlite")
    repo.open_mandate(ASOF, 100_000_000)
    repo.set_initial_weight(3.0, 30_000_000)
    repo.save_tick(ASOF, "live", {"cash": 100_000_000, "grams_18k": 0, "paxg_oz": 0, "xaut_oz": 0})
    repo.save_signal(Signal("BUY", (Leg("buy", "paxg", 1.0),), 0.4, 12.0, ("deploy into paxg",), ASOF))
    session = Session(settings, repo)
    assert session.pending is not None
    assert session.pending.legs[0].instrument == "paxg"
    assert session.portfolio.cash_toman == 100_000_000

    later = ASOF + timedelta(minutes=1)
    repo.save_trade(
        Fill(
            ts=later,
            instrument="paxg",
            side="buy",
            qty=0.01,
            price=1_000_000_000,
            fee_toman=1,
            notional_toman=10_000_000,
            cash_after=90_000_000,
            pure_grams_after=0.3,
        )
    )
    filled = Session(settings, repo)
    assert filled.pending is None
