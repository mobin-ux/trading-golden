from goldarb.constants import MESGHAL_PER_18K_GRAM, OZ_GRAMS, PURITY_18K
from goldarb.numbers import parse_number, to_toman
from goldarb.units import fair_18k, eighteen_k_from_mesghal, implied_usd_from_18k, pure_gram_from_18k, pure_gram_from_oz


def test_reference_fair_value():
    price = fair_18k(3600, 300_000)
    assert price == 3600 * 300_000 * PURITY_18K / OZ_GRAMS
    assert implied_usd_from_18k(price, 3600) == 300_000
    assert pure_gram_from_18k(price) == price / PURITY_18K
    assert pure_gram_from_oz(price * OZ_GRAMS / PURITY_18K) == price / PURITY_18K


def test_mesghal_identity():
    mesghal = 116_246_000
    assert eighteen_k_from_mesghal(mesghal) == mesghal / MESGHAL_PER_18K_GRAM


def test_numbers_accept_persian_digits_and_rial():
    assert parse_number("۲۶۸,۳۷۶,۰۰۰") == 268_376_000
    assert to_toman(268_376_000, "rial") == 26_837_600
    assert to_toman(26_837_600, "toman") == 26_837_600
