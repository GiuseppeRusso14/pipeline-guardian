from collections.abc import Callable
from datetime import date
from pathlib import Path

import httpx
import pytest

from demo_pipeline.sources import (
    SourceFormatError,
    SourceHTTPError,
    acquire,
    parse_api_csv,
    parse_daily_xml,
)

FIXTURES = Path(__file__).parent / "fixtures"
DAILY_XML = (FIXTURES / "ecb_daily_2026-12-14.xml").read_text()
API_CSV = (FIXTURES / "ecb_api_2026-05-01.csv").read_text()
TODAY = date(2026, 12, 14)

Handler = Callable[[httpx.Request], httpx.Response]


def make_client(primary: Handler) -> tuple[httpx.Client, list[str]]:
    """A client whose primary host answers with `primary` and fallback with the real CSV."""
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.host)
        if request.url.host == "www.ecb.europa.eu":
            return primary(request)
        return httpx.Response(200, text=API_CSV)

    return httpx.Client(transport=httpx.MockTransport(handler)), calls


def test_parse_daily_xml() -> None:
    rates = parse_daily_xml(DAILY_XML)
    assert rates.date == date(2026, 12, 14)
    assert rates.source == "ecb-daily-xml"
    assert len(rates.rates) == 29
    assert rates.rates["USD"] == 1.0754


def test_parse_daily_xml_rejects_changed_format() -> None:
    with pytest.raises(SourceFormatError):
        parse_daily_xml(DAILY_XML.replace("rate=", "value="))
    with pytest.raises(SourceFormatError):
        parse_daily_xml("<html>Service temporarily unavailable</html>")


def test_parse_api_csv_keeps_only_latest_date() -> None:
    rates = parse_api_csv(API_CSV)
    assert rates.date == date(2026, 4, 30)  # 1 May is a TARGET holiday
    assert len(rates.rates) == 29
    assert "GRD" not in rates.rates  # discontinued series are dropped


def test_acquire_uses_primary_when_it_works() -> None:
    client, calls = make_client(lambda r: httpx.Response(200, text=DAILY_XML))
    assert acquire(client, TODAY, TODAY, "network_errors").source == "ecb-daily-xml"
    assert calls == ["www.ecb.europa.eu"]


def test_acquire_falls_back_on_network_errors() -> None:
    def timeout(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectTimeout("timed out", request=request)

    client, calls = make_client(timeout)
    assert acquire(client, TODAY, TODAY, "network_errors").source == "ecb-data-api"
    assert calls == ["www.ecb.europa.eu", "data-api.ecb.europa.eu"]


def test_acquire_does_not_fall_back_on_http_errors_by_default() -> None:
    client, calls = make_client(lambda r: httpx.Response(403, text="Access Denied"))
    with pytest.raises(SourceHTTPError) as exc_info:
        acquire(client, TODAY, TODAY, "network_errors")
    assert exc_info.value.status_code == 403
    assert calls == ["www.ecb.europa.eu"]


def test_acquire_falls_back_on_http_errors_when_allowed() -> None:
    client, _ = make_client(lambda r: httpx.Response(403, text="Access Denied"))
    assert acquire(client, TODAY, TODAY, "any_error").source == "ecb-data-api"


def test_acquire_replays_past_days_from_the_api() -> None:
    client, calls = make_client(lambda r: httpx.Response(500))
    rates = acquire(client, date(2026, 5, 1), TODAY, "network_errors")
    assert rates.date == date(2026, 4, 30)
    assert calls == ["data-api.ecb.europa.eu"]
