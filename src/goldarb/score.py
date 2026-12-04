"""Observed opportunity score. It is not a promise of profit."""

from __future__ import annotations


def _group_failed(flags: dict, names: tuple[str, ...]) -> bool:
    present = [flags[name] for name in names if name in flags]
    return bool(present) and all(flag == "bad" for flag in present)


def _first_usable(flags: dict, names: tuple[str, ...]) -> str | None:
    for name in names:
        if flags.get(name) not in (None, "bad"):
            return flags[name]
    return None


def opportunity_score(z: float | None, edge_bps: float | None, quality: dict | None) -> float | None:
    """0 to 100 from the live z-score, the cost-adjusted edge, and quote quality.

    A visible gap scores higher. A gap that does not clear costs is capped.
    The score looks at the legs that form the spread: domestic 18k, one dollar
    rate, spot gold, and one token book. A missing Emami, mesghal, or the
    unused token does not zero it. A failed quote on every copy of a required
    leg does. Nothing here is a forecast of Toman profit.
    """
    if z is None:
        return None
    flags = quality or {}
    if flags.get("gold_18k") == "bad" or flags.get("xau_usd") == "bad":
        return 0.0
    if _group_failed(flags, ("usd_free", "usdt")) or _group_failed(flags, ("paxg_toman", "xaut_toman")):
        return 0.0
    watched = [flags[name] for name in ("gold_18k", "xau_usd") if name in flags and flags[name] != "bad"]
    for group in (("usd_free", "usdt"), ("paxg_toman", "xaut_toman")):
        usable = _first_usable(flags, group)
        if usable is not None:
            watched.append(usable)
    magnitude = min(1.0, abs(float(z)) / 3.0)
    tradable = 1.0 if (edge_bps or 0) > 0 else 0.35
    degraded = 0.7 if any(flag == "degraded" for flag in watched) else 1.0
    return round(100.0 * magnitude * tradable * degraded, 1)
