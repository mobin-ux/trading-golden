"""Pure-gram accounting and fair-value identities."""

from __future__ import annotations

from goldarb.constants import EMAMI_PURE_GRAMS, MESGHAL_PER_18K_GRAM, OZ_GRAMS, PURITY_18K


def pure_gram_from_18k(price_18k_toman: float) -> float:
    return price_18k_toman / PURITY_18K


def eighteen_k_from_pure_gram(pure_gram_toman: float) -> float:
    return pure_gram_toman * PURITY_18K


def eighteen_k_from_mesghal(mesghal_toman: float) -> float:
    return mesghal_toman / MESGHAL_PER_18K_GRAM


def pure_gram_from_oz(price_oz_toman: float) -> float:
    return price_oz_toman / OZ_GRAMS


def fair_18k(xau_usd: float, fx_toman_per_usd: float) -> float:
    """Toman price of one gram of 18k gold implied by spot and an FX rate."""
    return xau_usd * fx_toman_per_usd * PURITY_18K / OZ_GRAMS


def implied_usd_from_18k(price_18k_toman: float, xau_usd: float) -> float:
    return price_18k_toman * OZ_GRAMS / (xau_usd * PURITY_18K)


def bubble_pct(market: float, fair: float) -> float:
    return (market / fair - 1.0) * 100.0


def coin_pure_gram(emami_toman: float) -> float:
    return emami_toman / EMAMI_PURE_GRAMS
