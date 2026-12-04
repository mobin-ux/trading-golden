"""Clearly labelled synthetic paths. An OU spread around a spot and FX random walk."""

from __future__ import annotations

import math
import random
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from goldarb.constants import EMAMI_PURE_GRAMS, MESGHAL_PER_18K_GRAM, OZ_GRAMS, PURITY_18K
from goldarb.observe import Bar

SYNTHETIC_BANNER = "SYNTHETIC DATA — not a market record"


def generate_synthetic(
    n: int = 240,
    seed: int = 7,
    start: datetime | None = None,
    bar_seconds: int = 86400,
) -> list[Bar]:
    rng = random.Random(seed)
    if start is None:
        start = datetime(2026, 1, 3, 12, 0, tzinfo=ZoneInfo("Asia/Tehran"))
    theta = 0.0
    phi = 0.9
    spread = 0.03
    xau = 3600.0
    fx = 300_000.0
    rows: list[Bar] = []
    ts = start
    for _ in range(n):
        spread = theta + phi * (spread - theta) + rng.gauss(0, 0.012)
        xau = max(1800.0, xau * math.exp(rng.gauss(0.00015, 0.006)))
        fx = max(50_000.0, fx * math.exp(rng.gauss(0.0004, 0.004)))
        usdt = fx * (1.02 + rng.gauss(0, 0.004))
        paxg_usdt = xau * (1.004 + rng.gauss(0, 0.0015))
        paxg = paxg_usdt * usdt
        xaut = paxg * (1 + rng.gauss(0, 0.001))
        gold = PURITY_18K * (paxg / OZ_GRAMS) * math.exp(spread)
        emami = (gold / PURITY_18K) * EMAMI_PURE_GRAMS * 1.03
        mesghal = gold * MESGHAL_PER_18K_GRAM
        rows.append(
            Bar(
                ts=ts,
                gold_18k=gold,
                usd_free=fx,
                usdt=usdt,
                xau_usd=xau,
                paxg_toman=paxg,
                xaut_toman=xaut,
                emami=emami,
                mesghal=mesghal,
                paxg_usdt=paxg_usdt,
                synthetic=True,
                bar_seconds=bar_seconds,
                origin="synthetic",
            )
        )
        ts = ts + timedelta(seconds=bar_seconds)
    return rows
