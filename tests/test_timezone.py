from datetime import datetime, timedelta, timezone

import pytest

from app.core.timezone import SAST, now_sast, today_sast, to_sast


def test_now_sast_returns_timezone_aware_south_african_time():
    value = now_sast()
    assert value.tzinfo == SAST
    assert value.utcoffset() == timedelta(hours=2)


def test_today_sast_uses_south_african_calendar_date():
    assert today_sast() == now_sast().date()


def test_to_sast_converts_without_changing_the_instant():
    original = datetime(2026, 12, 14, 12, 0, tzinfo=timezone.utc)
    converted = to_sast(original)

    assert converted is not None
    assert converted.hour == 14
    assert converted.utcoffset() == timedelta(hours=2)
    assert converted.timestamp() == original.timestamp()


def test_to_sast_rejects_naive_datetimes():
    with pytest.raises(ValueError):
        to_sast(datetime(2026, 12, 14, 12, 0))
