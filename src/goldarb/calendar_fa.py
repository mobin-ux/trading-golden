"""Gregorian to Jalali, and Persian digits for reports."""

from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

_DIGITS = str.maketrans("0123456789", "۰۱۲۳۴۵۶۷۸۹")


def gregorian_to_jalali(gy: int, gm: int, gd: int) -> tuple[int, int, int]:
    """Civil Jalali date. 2026-12-03 is 1405-09-12."""
    month_days = [0, 31, 59, 90, 120, 151, 181, 212, 243, 273, 304, 334]
    gy2 = gy + 1 if gm > 2 else gy
    days = 355666 + (365 * gy) + ((gy2 + 3) // 4) - ((gy2 + 99) // 100) + ((gy2 + 399) // 400) + gd + month_days[gm - 1]
    jy = -1595 + 33 * (days // 12053)
    days %= 12053
    jy += 4 * (days // 1461)
    days %= 1461
    if days > 365:
        jy += (days - 1) // 365
        days = (days - 1) % 365
    if days < 186:
        jm = 1 + days // 31
        jd = 1 + (days % 31)
    else:
        jm = 7 + (days - 186) // 30
        jd = 1 + ((days - 186) % 30)
    return jy, jm, jd


def persian_digits(value: object) -> str:
    return str(value).translate(_DIGITS)


def format_jalali(ts: datetime) -> str:
    if ts.tzinfo is not None:
        ts = ts.astimezone(ZoneInfo("Asia/Tehran"))
    jy, jm, jd = gregorian_to_jalali(ts.year, ts.month, ts.day)
    clock = f"{ts.hour:02d}:{ts.minute:02d}"
    return persian_digits(f"{jy:04d}/{jm:02d}/{jd:02d} {clock}")
