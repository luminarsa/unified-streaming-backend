from datetime import datetime, timedelta, timezone

from app.services.subscription_periods import add_billing_interval


def test_december_activation_receives_31_days():
    start = datetime(2026, 12, 5, tzinfo=timezone.utc)
    assert add_billing_interval(start, "monthly") == start + timedelta(days=31)


def test_january_activation_receives_31_days_even_when_end_is_in_february():
    start = datetime(2027, 1, 31, 12, 30, tzinfo=timezone.utc)
    assert add_billing_interval(start, "monthly") == datetime(2027, 3, 3, 12, 30, tzinfo=timezone.utc)


def test_february_activation_receives_28_days_in_non_leap_year():
    start = datetime(2027, 2, 5, tzinfo=timezone.utc)
    assert add_billing_interval(start, "monthly") == start + timedelta(days=28)


def test_february_activation_receives_29_days_in_leap_year():
    start = datetime(2028, 2, 5, tzinfo=timezone.utc)
    assert add_billing_interval(start, "monthly") == start + timedelta(days=29)


def test_april_activation_receives_30_days():
    start = datetime(2027, 4, 5, tzinfo=timezone.utc)
    assert add_billing_interval(start, "monthly") == start + timedelta(days=30)


def test_may_activation_receives_31_days():
    start = datetime(2027, 5, 5, tzinfo=timezone.utc)
    assert add_billing_interval(start, "monthly") == start + timedelta(days=31)


def test_monthly_period_preserves_time_and_timezone():
    start = datetime(2026, 12, 20, 15, 45, 30, tzinfo=timezone.utc)
    assert add_billing_interval(start, "monthly") == datetime(2027, 1, 20, 15, 45, 30, tzinfo=timezone.utc)
