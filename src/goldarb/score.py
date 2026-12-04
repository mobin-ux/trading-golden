"""Observed opportunity score. It is not a promise of profit."""

from __future__ import annotations


def opportunity_score(z: float | None, edge_bps: float | None, quality: dict | None) -> float | None:
    """0 to 100 from the live z-score, the cost-adjusted edge, and quote quality.

    A visible gap scores higher. A gap that does not clear costs is capped,
    and a failed quote scores zero. Nothing here is a forecast of Toman profit.
    """
    if z is None:
        return None
    flags = list((quality or {}).values())
    if any(flag == "bad" for flag in flags):
        return 0.0
    magnitude = min(1.0, abs(float(z)) / 3.0)
    tradable = 1.0 if (edge_bps or 0) > 0 else 0.35
    degraded = 0.7 if any(flag == "degraded" for flag in flags) else 1.0
    return round(100.0 * magnitude * tradable * degraded, 1)
