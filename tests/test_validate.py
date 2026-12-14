from datetime import date

import pytest

from demo_pipeline.models import DailyRates
from demo_pipeline.validate import NoNewData, ValidationError, validate

DAY = date(2026, 12, 14)
GOOD_RATES = {"USD": 1.0754, "JPY": 174.07, "GBP": 0.83538, "CHF": 0.9306} | {
    f"X{i:02d}": 1.0 + i for i in range(20)
}


def rates(day: date = DAY, **overrides: float) -> DailyRates:
    return DailyRates(date=day, source="ecb-daily-xml", rates=GOOD_RATES | overrides)


def test_valid_rates_pass() -> None:
    validate(rates(), DAY)


def test_older_data_is_no_new_data() -> None:
    with pytest.raises(NoNewData, match="2026-12-11"):
        validate(rates(date(2026, 12, 11)), DAY)


def test_missing_required_currency() -> None:
    data = rates()
    del data.rates["USD"]
    with pytest.raises(ValidationError, match="USD"):
        validate(data, DAY)


def test_too_few_currencies() -> None:
    data = DailyRates(
        date=DAY, source="ecb-daily-xml", rates={"USD": 1, "JPY": 1, "GBP": 1, "CHF": 1}
    )
    with pytest.raises(ValidationError, match="only 4"):
        validate(data, DAY)


def test_non_positive_rate() -> None:
    with pytest.raises(ValidationError, match="JPY"):
        validate(rates(JPY=0.0), DAY)


def test_out_of_scale_values_are_not_caught() -> None:
    """By design: spotting anomalies against history is left to the guardian."""
    validate(rates(USD=107.54), DAY)
