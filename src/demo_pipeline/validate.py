"""Validation of acquired rates before they enter the history.

Deliberately naive, like many real pipelines: it checks shape and freshness, but it does
not consult the business-day calendar and does not compare values with previous days.
So a holiday raises a "no new data" failure, and an out-of-scale value goes through.
Telling those cases apart is the guardian's job.
"""

import math
from datetime import date

from demo_pipeline.models import DailyRates

REQUIRED_CURRENCIES = frozenset({"USD", "JPY", "GBP", "CHF"})
MIN_CURRENCIES = 20


class ValidationError(Exception):
    """The acquired data cannot be stored."""


class NoNewData(ValidationError):
    """The source has nothing newer than a previous day."""


def validate(rates: DailyRates, as_of: date) -> None:
    if rates.date < as_of:
        raise NoNewData(f"latest data from {rates.source} is for {rates.date}, expected {as_of}")
    if rates.date > as_of:
        raise ValidationError(f"{rates.source} returned data for {rates.date}, after {as_of}")

    missing = REQUIRED_CURRENCIES - rates.rates.keys()
    if missing:
        raise ValidationError(f"missing required currencies: {', '.join(sorted(missing))}")
    if len(rates.rates) < MIN_CURRENCIES:
        raise ValidationError(
            f"only {len(rates.rates)} currencies, expected at least {MIN_CURRENCIES}"
        )
    invalid = sorted(c for c, v in rates.rates.items() if not (math.isfinite(v) and v > 0))
    if invalid:
        raise ValidationError(f"non-positive or non-finite rates: {', '.join(invalid)}")
