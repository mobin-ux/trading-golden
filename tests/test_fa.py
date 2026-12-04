from datetime import datetime
from zoneinfo import ZoneInfo

from goldarb.calendar_fa import format_jalali, gregorian_to_jalali, persian_digits
from goldarb.score import opportunity_score


def test_known_jalali_day_from_the_tgju_history_fixture():
    assert gregorian_to_jalali(2026, 12, 3) == (1405, 9, 12)
    stamp = datetime(2026, 12, 3, 12, 0, tzinfo=ZoneInfo("Asia/Tehran"))
    assert format_jalali(stamp).startswith("۱۴۰۵/۰۹/۱۲")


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
