"""Causal analytics. Every function at index i uses only observations up to i."""

from __future__ import annotations

import math
from collections.abc import Sequence

from goldarb.models import Features, Observation
from goldarb.units import bubble_pct, coin_pure_gram, fair_18k, implied_usd_from_18k, pure_gram_from_18k, pure_gram_from_oz


def _median(values: Sequence[float]) -> float:
    ordered = sorted(values)
    n = len(ordered)
    if n % 2:
        return ordered[n // 2]
    return (ordered[n // 2 - 1] + ordered[n // 2]) / 2.0


def ewma_variance(returns: Sequence[float], lam: float) -> list[float | None]:
    """RiskMetrics variance. Output i depends only on returns[: i + 1]."""
    out: list[float | None] = []
    var: float | None = None
    for ret in returns:
        if ret is None:
            out.append(var**0.5 if var is not None else None)
            continue
        var = (1 - lam) * ret * ret if var is None else lam * var + (1 - lam) * ret * ret
        out.append(math.sqrt(var))
    return out


def momentum(series: Sequence[float | None], window: int) -> list[float | None]:
    out: list[float | None] = []
    for i, value in enumerate(series):
        prev = series[i - window] if i >= window else None
        if value is None or prev is None or prev == 0:
            out.append(None)
        else:
            out.append(value - prev)
    return out


def rolling_corr(left: Sequence[float | None], right: Sequence[float | None], window: int) -> list[float | None]:
    out: list[float | None] = []
    for i in range(len(left)):
        if i + 1 < window:
            out.append(None)
            continue
        xs = left[i + 1 - window : i + 1]
        ys = right[i + 1 - window : i + 1]
        pairs = [(a, b) for a, b in zip(xs, ys) if a is not None and b is not None]
        if len(pairs) < max(5, window // 2):
            out.append(None)
            continue
        mx = sum(a for a, _ in pairs) / len(pairs)
        my = sum(b for _, b in pairs) / len(pairs)
        varx = sum((a - mx) ** 2 for a, _ in pairs)
        vary = sum((b - my) ** 2 for _, b in pairs)
        if varx <= 1e-18 or vary <= 1e-18:
            out.append(None)
            continue
        cov = sum((a - mx) * (b - my) for a, b in pairs)
        out.append(cov / math.sqrt(varx * vary))
    return out


def lead_lag_beta(domestic: Sequence[float | None], intl: Sequence[float | None], window: int) -> list[float | None]:
    """Beta of domestic return on the previous international return. Causal stickiness."""
    out: list[float | None] = []
    for i in range(len(domestic)):
        if i < window:
            out.append(None)
            continue
        pairs = []
        for j in range(i - window + 1, i + 1):
            y = domestic[j]
            x = intl[j - 1] if j else None
            if y is not None and x is not None:
                pairs.append((x, y))
        if len(pairs) < max(5, window // 2):
            out.append(None)
            continue
        mx = sum(a for a, _ in pairs) / len(pairs)
        my = sum(b for _, b in pairs) / len(pairs)
        varx = sum((a - mx) ** 2 for a, _ in pairs)
        if varx <= 1e-18:
            out.append(None)
            continue
        cov = sum((a - mx) * (b - my) for a, b in pairs)
        out.append(cov / varx)
    return out


def variance_ratio(returns: Sequence[float | None], q: int, window: int) -> list[float | None]:
    """var(q-period sum) / (q * var(1-period)). Values above 1 lean trending."""
    out: list[float | None] = []
    for i in range(len(returns)):
        if i + 1 < window + q:
            out.append(None)
            continue
        window_returns = returns[i + 1 - window : i + 1]
        simple = [value for value in window_returns if value is not None]
        if len(simple) < window // 2:
            out.append(None)
            continue
        mean = sum(simple) / len(simple)
        var1 = sum((value - mean) ** 2 for value in simple) / len(simple)
        if var1 <= 1e-18:
            out.append(None)
            continue
        summed = []
        series = returns[: i + 1]
        for end in range(q - 1, len(series)):
            chunk = series[end + 1 - q : end + 1]
            if any(value is None for value in chunk):
                continue
            if end < i + 1 - window:
                continue
            summed.append(sum(chunk))  # type: ignore[arg-type]
        if len(summed) < 5:
            out.append(None)
            continue
        mean_q = sum(summed) / len(summed)
        varq = sum((value - mean_q) ** 2 for value in summed) / len(summed)
        out.append(varq / (q * var1))
    return out


def _ar1(values: Sequence[float]) -> tuple[float, float, float] | None:
    n = len(values) - 1
    if n < 8:
        return None
    xs = values[:-1]
    ys = values[1:]
    mx = sum(xs) / n
    my = sum(ys) / n
    varx = sum((x - mx) ** 2 for x in xs)
    if varx <= 1e-18:
        return None
    cov = sum((x - mx) * (y - my) for x, y in zip(xs, ys))
    phi = cov / varx
    intercept = my - phi * mx
    resid = [y - (intercept + phi * x) for x, y in zip(xs, ys)]
    sigma = math.sqrt(sum(item * item for item in resid) / max(n - 2, 1))
    return intercept, phi, sigma


def ou_fit(series: Sequence[float | None], window: int) -> list[dict | None]:
    out: list[dict | None] = []
    for i in range(len(series)):
        if i + 1 < window:
            out.append(None)
            continue
        chunk = series[i + 1 - window : i + 1]
        if any(value is None for value in chunk):
            out.append(None)
            continue
        clean = [float(value) for value in chunk if value is not None]
        fitted = _ar1(clean)
        if fitted is None:
            out.append(None)
            continue
        intercept, phi, sigma = fitted
        if not -0.999 < phi < 0.999 or phi <= 0:
            out.append({"phi": phi, "theta": None, "half_life": None, "z": None, "sigma": sigma})
            continue
        theta = intercept / (1 - phi)
        eq = sigma / math.sqrt(1 - phi * phi)
        kappa = -math.log(phi)
        half_life = math.log(2) / kappa if kappa > 0 else None
        z = (clean[-1] - theta) / eq if eq > 1e-12 else None
        out.append(
            {
                "phi": phi,
                "theta": theta,
                "half_life": half_life,
                "z": z,
                "sigma": eq,
                "resid": sigma,
            }
        )
    return out


def _ret(series: Sequence[float | None]) -> list[float | None]:
    out: list[float | None] = [None]
    for i in range(1, len(series)):
        prev, cur = series[i - 1], series[i]
        if prev is None or cur is None or prev <= 0 or cur <= 0:
            out.append(None)
        else:
            out.append(math.log(cur / prev))
    return out


def domestic_pure(obs: Observation) -> float | None:
    if obs.gold_18k is None or obs.gold_18k <= 0:
        return None
    return pure_gram_from_18k(obs.gold_18k)


def intl_pure(obs: Observation) -> tuple[float | None, bool]:
    if obs.paxg_toman and obs.paxg_toman > 0:
        return pure_gram_from_oz(obs.paxg_toman), False
    if obs.xaut_toman and obs.xaut_toman > 0:
        return pure_gram_from_oz(obs.xaut_toman), False
    fx = obs.usdt or obs.usd_free
    if obs.xau_usd and fx:
        return pure_gram_from_oz(obs.xau_usd * fx), True
    if obs.paxg_usdt and obs.usdt:
        return pure_gram_from_oz(obs.paxg_usdt * obs.usdt), True
    return None, True


def cross_spread(obs: Observation) -> tuple[float | None, bool, float | None, float | None]:
    dom = domestic_pure(obs)
    intl, proxy = intl_pure(obs)
    if dom is None or intl is None or dom <= 0 or intl <= 0:
        return None, proxy, dom, intl
    return math.log(dom / intl), proxy, dom, intl


def level_facts(obs: Observation) -> dict[str, float | None]:
    fair_free = fair_18k(obs.xau_usd, obs.usd_free) if obs.xau_usd and obs.usd_free else None
    fair_usdt = fair_18k(obs.xau_usd, obs.usdt) if obs.xau_usd and obs.usdt else None
    bubble_free = bubble_pct(obs.gold_18k, fair_free) if obs.gold_18k and fair_free else None
    bubble_usdt = bubble_pct(obs.gold_18k, fair_usdt) if obs.gold_18k and fair_usdt else None
    implied = implied_usd_from_18k(obs.gold_18k, obs.xau_usd) if obs.gold_18k and obs.xau_usd else None
    coin = None
    if obs.emami and obs.gold_18k:
        coin = bubble_pct(coin_pure_gram(obs.emami), pure_gram_from_18k(obs.gold_18k))
    premium = None
    if obs.paxg_usdt and obs.xau_usd:
        premium = bubble_pct(obs.paxg_usdt, obs.xau_usd)
    gap = bubble_pct(obs.usdt, obs.usd_free) if obs.usdt and obs.usd_free else None
    return {
        "fair_18k_free": fair_free,
        "fair_18k_usdt": fair_usdt,
        "bubble_free_pct": bubble_free,
        "bubble_usdt_pct": bubble_usdt,
        "implied_usd": implied,
        "coin_bubble_pct": coin,
        "paxg_premium_pct": premium,
        "usdt_gap_pct": gap,
    }


def feature_frame(history: Sequence[Observation], strategy: dict) -> list[Features]:
    """One feature row per observation. Row i uses only history[: i + 1]."""
    if not history:
        return []
    window = int(strategy["ou_window"])
    min_history = int(strategy["min_history"])
    level_window = int(strategy.get("level_window") or max(window, min_history))
    spreads: list[float | None] = []
    doms: list[float | None] = []
    intls: list[float | None] = []
    proxies: list[bool] = []
    for obs in history:
        spread, is_proxy, dom, intl = cross_spread(obs)
        spreads.append(spread)
        doms.append(dom)
        intls.append(intl)
        proxies.append(is_proxy)
    x_diff: list[float | None] = [None]
    for i in range(1, len(spreads)):
        if spreads[i] is None or spreads[i - 1] is None:
            x_diff.append(None)
        else:
            x_diff.append(spreads[i] - spreads[i - 1])  # type: ignore[operator]
    dom_ret = _ret(doms)
    intl_ret = _ret(intls)
    vols = ewma_variance(x_diff, float(strategy["ewma_lambda"]))
    moms = momentum(spreads, int(strategy["momentum_window"]))
    corr = rolling_corr(dom_ret, intl_ret, int(strategy["corr_window"]))
    beta = lead_lag_beta(dom_ret, intl_ret, int(strategy["leadlag_window"]))
    vr = variance_ratio(dom_ret, int(strategy["vr_q"]), int(strategy["corr_window"]))
    fitted = ou_fit(spreads, window)
    fitted_level = ou_fit(spreads, level_window) if level_window != window else fitted
    rows: list[Features] = []
    known = 0
    for i, obs in enumerate(history):
        if spreads[i] is not None:
            known += 1
        last = fitted[i] if fitted else None
        level = fitted_level[i] if fitted_level else None
        facts = level_facts(obs)
        ready = known >= min_history and spreads[i] is not None
        notes: list[str] = []
        if proxies[i]:
            notes.append("international pure-gram price is a proxy, not a Nobitex book")
        if not ready:
            notes.append(f"warming up ({known}/{min_history})")
        rows.append(
            Features(
                ready=ready,
                x=spreads[i],
                x_proxy=proxies[i],
                theta=None if not last else last.get("theta"),
                phi=None if not last else last.get("phi"),
                half_life=None if not last else last.get("half_life"),
                z=None if not last else last.get("z"),
                z_level=None if not level else level.get("z"),
                theta_level=None if not level else level.get("theta"),
                sigma=None if not last else last.get("sigma"),
                ewma_vol=vols[i] if vols else None,
                momentum_x=moms[i] if moms else None,
                corr=corr[i] if corr else None,
                lead_lag_beta=beta[i] if beta else None,
                variance_ratio=vr[i] if vr else None,
                fair_18k_free=facts["fair_18k_free"],
                fair_18k_usdt=facts["fair_18k_usdt"],
                bubble_free_pct=facts["bubble_free_pct"],
                bubble_usdt_pct=facts["bubble_usdt_pct"],
                implied_usd=facts["implied_usd"],
                coin_bubble_pct=facts["coin_bubble_pct"],
                paxg_premium_pct=facts["paxg_premium_pct"],
                usdt_gap_pct=facts["usdt_gap_pct"],
                dom_pure=doms[i],
                paxg_pure=intls[i],
                notes=tuple(notes),
            )
        )
    return rows


def features_at(history: Sequence[Observation], strategy: dict) -> Features:
    """Features of the last observation. `history` must already be truncated to the present."""
    frame = feature_frame(history, strategy)
    if not frame:
        return Features(ready=False, notes=("empty history",))
    return frame[-1]


def gram_wealth(cash_toman: float, pure_grams: float, pure_gram_price: float | None) -> float:
    if pure_gram_price is None or pure_gram_price <= 0:
        return pure_grams
    return pure_grams + max(cash_toman, 0.0) / pure_gram_price
