"""Loose numeric parsing for market payloads."""

from __future__ import annotations

PERSIAN_DIGITS = str.maketrans("۰۱۲۳۴۵۶۷۸۹٫", "0123456789.")
ARABIC_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩", "0123456789")


def parse_number(value: object) -> float | None:
    if value is None:
        return None
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        if value != value:  # NaN
            return None
        return float(value)
    text = str(value).translate(PERSIAN_DIGITS).translate(ARABIC_DIGITS)
    text = text.replace(",", "").replace("٬", "").replace(" ", "").strip()
    if text in {"", "-", "None", "null"}:
        return None
    try:
        return float(text)
    except ValueError:
        return None


def to_toman(amount: float, unit: str) -> float:
    """Convert a quote into Toman. USD amounts are not Toman and must not be passed here."""
    key = unit.strip().lower()
    if key in {"rial", "irr", "ریال"}:
        return amount / 10.0
    if key in {"toman", "irt", "تومان"}:
        return amount
    raise ValueError(f"unsupported money unit {unit!r}")
