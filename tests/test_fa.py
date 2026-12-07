from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from goldarb.calendar_fa import format_jalali, gregorian_to_jalali, persian_digits
from goldarb.score import opportunity_score


def test_known_jalali_day_from_the_tgju_history_fixture():
    assert gregorian_to_jalali(2026, 12, 3) == (1405, 9, 12)
    stamp = datetime(2026, 12, 3, 12, 0, tzinfo=ZoneInfo("Asia/Tehran"))
    assert format_jalali(stamp).startswith("۱۴۰۵/۰۹/۱۲")


def test_jalali_clock_uses_tehran_not_utc():
    # 21:00 UTC is 00:30 the next day in Tehran.
    stamp = datetime(2026, 12, 6, 21, 0, tzinfo=timezone.utc)
    text = format_jalali(stamp)
    year, month, day = gregorian_to_jalali(2026, 12, 7)
    assert text.startswith(persian_digits(f"{year:04d}/{month:02d}/{day:02d}"))
    assert text.endswith(persian_digits("00:30"))


def test_persian_digits_leave_signs_alone():
    assert persian_digits("-12.5") == "-۱۲.۵"


def test_opportunity_score_uses_only_observed_inputs():
    assert opportunity_score(None, 10, {}) is None
    assert opportunity_score(1.5, -5, {"gold_18k": "bad"}) == 0.0
    visible = opportunity_score(1.5, -5, {"gold_18k": "good"})
    tradable = opportunity_score(1.5, 20, {"gold_18k": "good"})
    assert visible is not None and tradable is not None
    assert tradable > visible
    assert 0 <= tradable <= 100
    # An unused coin or the spare token being missing must not wipe a live spread.
    partial = {
        "gold_18k": "good",
        "usd_free": "good",
        "xau_usd": "degraded",
        "paxg_toman": "good",
        "xaut_toman": "bad",
        "emami": "bad",
        "mesghal": "bad",
    }
    kept = opportunity_score(1.5, 20, partial)
    assert kept is not None and kept > 0
    clean = opportunity_score(1.5, 20, {"gold_18k": "good", "xau_usd": "good", "paxg_toman": "good"})
    assert clean is not None and kept < clean
    assert opportunity_score(1.5, 20, {"gold_18k": "good", "paxg_toman": "bad", "xaut_toman": "bad"}) == 0.0
    assert opportunity_score(1.5, 20, {"usd_free": "bad", "usdt": "good", "paxg_toman": "good"}) > 0
