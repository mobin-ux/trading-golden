"""Sharpe ratio and Bailey–López de Prado deflated Sharpe on gram-wealth returns."""

from __future__ import annotations

import math

EULER = 0.5772156649015329


def norm_cdf(x: float) -> float:
    return 0.5 * (1.0 + math.erf(x / math.sqrt(2.0)))


def norm_ppf(p: float) -> float:
    if not 0.0 < p < 1.0:
        raise ValueError(f"probability out of range: {p}")
    a = (
        -3.969683028665376e01,
        2.209460984245205e02,
        -2.759285104469687e02,
        1.383577518672690e02,
        -3.066479806614716e01,
        2.506628277459239e00,
    )
    b = (
        -5.447609879822406e01,
        1.615858368580409e02,
        -1.556989798598866e02,
        6.680131188771972e01,
        -1.328068155288572e01,
    )
    c = (
        -7.784894002430293e-03,
        -3.223964580411365e-01,
        -2.400758277161838e00,
        -2.549732539343734e00,
        4.374664141464968e00,
        2.938163982698783e00,
    )
    d = (
        7.784695709041462e-03,
        3.224671290700398e-01,
        2.445134137142996e00,
        3.754408661907416e00,
    )
    plow = 0.02425
    phigh = 1 - plow
    if p < plow:
        q = math.sqrt(-2 * math.log(p))
        return (((((c[0] * q + c[1]) * q + c[2]) * q + c[3]) * q + c[4]) * q + c[5]) / (
            (((d[0] * q + d[1]) * q + d[2]) * q + d[3]) * q + 1
        )
    if p > phigh:
        q = math.sqrt(-2 * math.log(1 - p))
        return -(((((c[0] * q + c[1]) * q + c[2]) * q + c[3]) * q + c[4]) * q + c[5]) / (
            (((d[0] * q + d[1]) * q + d[2]) * q + d[3]) * q + 1
        )
    q = p - 0.5
    r = q * q
    return (((((a[0] * r + a[1]) * r + a[2]) * r + a[3]) * r + a[4]) * r + a[5]) * q / (
        ((((b[0] * r + b[1]) * r + b[2]) * r + b[3]) * r + b[4]) * r + 1
    )


def log_returns(levels: list[float]) -> list[float]:
    out: list[float] = []
    for prev, cur in zip(levels, levels[1:]):
        if prev is None or cur is None or prev <= 0 or cur <= 0:
            continue
        out.append(math.log(cur / prev))
    return out


def sharpe_ratio(returns: list[float]) -> float | None:
    if len(returns) < 3:
        return None
    mean = sum(returns) / len(returns)
    var = sum((value - mean) ** 2 for value in returns) / (len(returns) - 1)
    if var <= 1e-18:
        return None
    return mean / math.sqrt(var)


def _moments(returns: list[float]) -> tuple[float, float]:
    n = len(returns)
    mean = sum(returns) / n
    m2 = sum((value - mean) ** 2 for value in returns) / n
    if m2 <= 1e-18:
        return 0.0, 3.0
    m3 = sum((value - mean) ** 3 for value in returns) / n
    m4 = sum((value - mean) ** 4 for value in returns) / n
    return m3 / (m2 ** 1.5), m4 / (m2 ** 2)


def deflated_sharpe(returns: list[float], trials: int) -> float | None:
    """Probability the Sharpe beats the expected maximum from `trials` null tries."""
    sr = sharpe_ratio(returns)
    if sr is None:
        return None
    length = len(returns)
    skew, kurt = _moments(returns)
    denom = 1 - skew * sr + ((kurt - 1) / 4) * sr * sr
    if denom <= 1e-12 or length < 3:
        return None
    if trials <= 1:
        sr0 = 0.0
    else:
        sr0 = math.sqrt(denom / (length - 1)) * (
            (1 - EULER) * norm_ppf(1 - 1 / trials) + EULER * norm_ppf(1 - 1 / (trials * math.e))
        )
    z = (sr - sr0) * math.sqrt(length - 1) / math.sqrt(denom)
    return norm_cdf(z)


def max_drawdown(levels: list[float]) -> float | None:
    peak = None
    worst = 0.0
    seen = False
    for level in levels:
        if level is None or level <= 0:
            continue
        seen = True
        peak = level if peak is None else max(peak, level)
        if peak:
            worst = max(worst, (peak - level) / peak)
    return worst if seen else None
