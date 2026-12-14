from datetime import date

import pytest

from demo_pipeline.business_days import (
    closing_reason,
    easter_sunday,
    is_business_day,
    previous_business_day,
)


@pytest.mark.parametrize(
    ("year", "expected"),
    [
        (2024, date(2024, 3, 31)),
        (2025, date(2025, 4, 20)),
        (2026, date(2026, 4, 5)),
        (2027, date(2027, 3, 28)),
        (2038, date(2038, 4, 25)),
    ],
)
def test_easter_sunday(year: int, expected: date) -> None:
    assert easter_sunday(year) == expected


@pytest.mark.parametrize(
    ("day", "reason"),
    [
        (date(2026, 1, 1), "New Year's Day"),
        (date(2026, 4, 3), "Good Friday"),
        (date(2026, 4, 6), "Easter Monday"),
        (date(2026, 5, 1), "Labour Day"),
        (date(2026, 12, 25), "Christmas Day"),
        (date(2026, 12, 12), "Saturday"),
        (date(2026, 12, 13), "Sunday"),
    ],
)
def test_closing_days(day: date, reason: str) -> None:
    assert closing_reason(day) == reason
    assert not is_business_day(day)


@pytest.mark.parametrize(
    "day",
    [
        date(2026, 12, 14),  # an ordinary Monday
        date(2026, 12, 24),  # Christmas Eve: TARGET stays open
        date(2025, 8, 15),  # Italian national holidays are not TARGET holidays
        date(2026, 6, 2),
    ],
)
def test_business_days(day: date) -> None:
    assert is_business_day(day)


def test_previous_business_day_skips_weekend_and_holidays() -> None:
    assert previous_business_day(date(2026, 12, 14)) == date(2026, 12, 11)  # Mon -> Fri
    assert previous_business_day(date(2026, 4, 7)) == date(2026, 4, 2)  # after Easter
    assert previous_business_day(date(2026, 12, 28)) == date(2026, 12, 24)  # after Christmas
