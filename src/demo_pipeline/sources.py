"""Acquisition of euro reference rates from the ECB, with a fallback source.

Primary: the daily XML file, which only ever holds the latest published day.
Fallback: the ECB Data Portal API (SDMX, CSV), which can answer for any date.
"""

import csv
import io
import logging
import xml.etree.ElementTree as ET
from datetime import date
from typing import Literal

import httpx

from demo_pipeline.models import DailyRates

log = logging.getLogger(__name__)

PRIMARY_URL = "https://www.ecb.europa.eu/stats/eurofxref/eurofxref-daily.xml"
FALLBACK_URL = "https://data-api.ecb.europa.eu/service/data/EXR/D..EUR.SP00.A"
ECB_NS = {"ecb": "http://www.ecb.int/vocabulary/2002-08-01/eurofxref"}

FallbackPolicy = Literal["network_errors", "any_error"]

# The Data Portal API can take over 20 s on a cold cache (observed 2026-12-14), then ~0.2 s.
FALLBACK_TIMEOUT_SECONDS = 60.0


class SourceError(Exception):
    """A source could not provide usable data."""

    def __init__(self, source: str, message: str) -> None:
        super().__init__(f"{source}: {message}")
        self.source = source


class SourceUnavailable(SourceError):
    """No HTTP response at all: timeout, refused connection, DNS failure."""


class SourceHTTPError(SourceError):
    """The source answered with an HTTP error status."""

    def __init__(self, source: str, status_code: int, body: str) -> None:
        snippet = " ".join(body.split())[:200]
        super().__init__(source, f"HTTP {status_code}: {snippet}")
        self.status_code = status_code


class SourceFormatError(SourceError):
    """The source answered, but the content is not in the expected format."""


def _get(
    client: httpx.Client,
    source: str,
    url: str,
    params: dict[str, str] | None = None,
    timeout: float | None = None,
) -> str:
    try:
        if timeout is None:
            response = client.get(url, params=params)
        else:
            response = client.get(url, params=params, timeout=timeout)
    except httpx.TransportError as exc:
        raise SourceUnavailable(source, f"{type(exc).__name__}: {exc}") from exc
    if response.is_error:
        raise SourceHTTPError(source, response.status_code, response.text)
    return response.text


def parse_daily_xml(text: str) -> DailyRates:
    """Parse the ECB daily XML (gesmes envelope with nested Cube elements)."""
    source = "ecb-daily-xml"
    try:
        root = ET.fromstring(text)
    except ET.ParseError as exc:
        raise SourceFormatError(source, f"invalid XML: {exc}") from exc

    day_cube = root.find("ecb:Cube/ecb:Cube[@time]", ECB_NS)
    if day_cube is None:
        raise SourceFormatError(source, "no <Cube time=...> element found")
    try:
        day = date.fromisoformat(day_cube.attrib["time"])
        rates = {
            cube.attrib["currency"]: float(cube.attrib["rate"])
            for cube in day_cube.findall("ecb:Cube", ECB_NS)
        }
    except (KeyError, ValueError) as exc:
        raise SourceFormatError(source, f"unexpected Cube attributes: {exc!r}") from exc
    if not rates:
        raise SourceFormatError(source, f"no rates found for {day}")
    return DailyRates(date=day, source=source, rates=rates)


def _api_observations(text: str) -> list[tuple[date, str, float]]:
    source = "ecb-data-api"
    rows = list(csv.DictReader(io.StringIO(text)))
    try:
        observations = [
            (date.fromisoformat(r["TIME_PERIOD"]), r["CURRENCY"], float(r["OBS_VALUE"]))
            for r in rows
            if r.get("OBS_VALUE")
        ]
    except (KeyError, ValueError) as exc:
        raise SourceFormatError(source, f"unexpected CSV content: {exc!r}") from exc
    if not observations:
        raise SourceFormatError(source, "no observations in response")
    return observations


def parse_api_csv(text: str) -> DailyRates:
    """Parse the Data Portal CSV, keeping only the most recent date it contains.

    With lastNObservations=1 the API returns the last observation of every series,
    including discontinued currencies (e.g. GRD, last quoted in 2000): those are dropped.
    """
    observations = _api_observations(text)
    latest = max(day for day, _, _ in observations)
    rates = {currency: value for day, currency, value in observations if day == latest}
    return DailyRates(date=latest, source="ecb-data-api", rates=rates)


def parse_api_csv_days(text: str) -> list[DailyRates]:
    """Parse a Data Portal CSV that covers a date range: one DailyRates per date, sorted."""
    by_day: dict[date, dict[str, float]] = {}
    for day, currency, value in _api_observations(text):
        by_day.setdefault(day, {})[currency] = value
    return [
        DailyRates(date=day, source="ecb-data-api", rates=rates)
        for day, rates in sorted(by_day.items())
    ]


def fetch_primary(client: httpx.Client) -> DailyRates:
    return parse_daily_xml(_get(client, "ecb-daily-xml", PRIMARY_URL))


def fetch_fallback(client: httpx.Client, as_of: date) -> DailyRates:
    """Latest rates published on or before `as_of`."""
    params = {"endPeriod": as_of.isoformat(), "lastNObservations": "1", "format": "csvdata"}
    text = _get(client, "ecb-data-api", FALLBACK_URL, params, timeout=FALLBACK_TIMEOUT_SECONDS)
    return parse_api_csv(text)


def acquire(
    client: httpx.Client, as_of: date, today: date, fallback_on: FallbackPolicy
) -> DailyRates:
    """Get the latest rates available as of `as_of`.

    A replay of a past day goes straight to the fallback, the only source with history.
    Otherwise the primary source is tried first, and the fallback only on the errors
    allowed by `fallback_on`.
    """
    if as_of < today:
        log.info("Replaying %s: using the Data Portal API", as_of)
        return fetch_fallback(client, as_of)

    log.info("Fetching %s", PRIMARY_URL)
    try:
        return fetch_primary(client)
    except SourceUnavailable as exc:
        log.warning("Primary source unavailable: %s", exc)
    except SourceError as exc:
        if fallback_on != "any_error":
            raise
        log.warning("Primary source failed: %s", exc)

    log.info("Trying fallback source %s", FALLBACK_URL)
    return fetch_fallback(client, as_of)


def fetch_range(client: httpx.Client, start: date, end: date) -> list[DailyRates]:
    """All published days between `start` and `end`, inclusive, from the Data Portal API."""
    params = {"startPeriod": start.isoformat(), "endPeriod": end.isoformat(), "format": "csvdata"}
    text = _get(client, "ecb-data-api", FALLBACK_URL, params, timeout=FALLBACK_TIMEOUT_SECONDS)
    return parse_api_csv_days(text)
