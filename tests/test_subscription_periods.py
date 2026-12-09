from datetime import datetime, timezone

from app.services.subscription_periods import add_billing_interval


def test_monthly_period_uses_full_calendar_month():
    start = datetime(2026, 12, 1, tzinfo=timezone.utc)
    assert add_billing_interval(start, "monthly") == datetime(2027, 1, 1, tzinfo=timezone.utc)


def test_february_month_is_shorter_in_non_leap_year():
    start = datetime(2027, 2, 1, tzinfo=timezone.utc)
    assert add_billing_interval(start, "monthly") == datetime(2027, 3, 1, tzinfo=timezone.utc)


def test_february_month_is_shorter_in_leap_year():
    start = datetime(2028, 2, 1, tzinfo=timezone.utc)
    assert add_billing_interval(start, "monthly") == datetime(2028, 3, 1, tzinfo=timezone.utc)


def test_month_end_is_clamped_when_next_month_is_shorter():
    start = datetime(2027, 1, 31, 12, 30, tzinfo=timezone.utc)
    assert add_billing_interval(start, "monthly") == datetime(2027, 2, 28, 12, 30, tzinfo=timezone.utc)


def test_month_end_is_clamped_in_leap_year():
    start = datetime(2028, 1, 31, 12, 30, tzinfo=timezone.utc)
    assert add_billing_interval(start, "monthly") == datetime(2028, 2, 29, 12, 30, tzinfo=timezone.utc)


def test_monthly_period_preserves_time_and_timezone():
    start = datetime(2026, 12, 20, 15, 45, 30, tzinfo=timezone.utc)
    assert add_billing_interval(start, "monthly") == datetime(2027, 1, 20, 15, 45, 30, tzinfo=timezone.utc)
