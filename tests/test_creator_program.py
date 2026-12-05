from decimal import Decimal

import pytest

from app.services.creator_program import (
    calculate_creator_commission,
    normalize_code,
)
from app.services.pricing import minor_units_to_major


def test_referral_code_normalization():
    assert normalize_code("  Thabo-10 ") == "THABO10"


@pytest.mark.parametrize(
    ("cycle", "expected_rate", "expected_commission"),
    [
        (1, Decimal("0.20"), Decimal("20.00")),
        (2, Decimal("0.15"), Decimal("15.00")),
        (3, Decimal("0.10"), Decimal("10.00")),
    ],
)
def test_creator_commission_cycles(cycle, expected_rate, expected_commission):
    assert calculate_creator_commission(Decimal("100.00"), cycle) == (
        expected_rate,
        expected_commission,
    )


def test_first_cycle_commission_uses_discounted_usd_capture():
    # $10.00 plan with a 10% first-invoice discount captures $9.00.
    assert calculate_creator_commission(Decimal("9.00"), 1) == (
        Decimal("0.20"),
        Decimal("1.80"),
    )


def test_creator_commission_stops_after_third_cycle():
    assert calculate_creator_commission(Decimal("100.00"), 4) is None


def test_creator_commission_uses_decimal_half_up_rounding():
    assert calculate_creator_commission(Decimal("99.99"), 1) == (
        Decimal("0.20"),
        Decimal("20.00"),
    )


@pytest.mark.parametrize(
    ("minor_units", "expected_zar"),
    [
        (10000, Decimal("100.00")),
        (9900, Decimal("99.00")),
        (14999, Decimal("149.99")),
    ],
)
def test_plan_minor_units_convert_to_rand(minor_units, expected_zar):
    assert minor_units_to_major(minor_units) == expected_zar


def test_plan_minor_units_reject_invalid_values():
    with pytest.raises(ValueError):
        minor_units_to_major("not-a-price")
