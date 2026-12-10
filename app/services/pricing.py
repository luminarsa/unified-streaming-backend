from decimal import Decimal, InvalidOperation, ROUND_HALF_UP


def minor_units_to_major(amount) -> Decimal:
    """Convert ZAR minor units to rand; 69990 represents R69.99."""
    try:
        value = Decimal(str(amount))
    except (InvalidOperation, TypeError, ValueError) as exc:
        raise ValueError("Plan price_minor must be a valid number.") from exc

    if not value.is_finite() or value < 0:
        raise ValueError("Plan price_minor must be a non-negative finite number.")

    return (value / Decimal("1000")).quantize(
        Decimal("0.01"),
        rounding=ROUND_HALF_UP,
    )
