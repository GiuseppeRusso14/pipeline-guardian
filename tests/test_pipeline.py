from datetime import UTC, date, datetime
from pathlib import Path

import httpx

from demo_pipeline.models import RunInfo
from demo_pipeline.pipeline import backfill, run_pipeline
from demo_pipeline.storage import LocalStorage

FIXTURES = Path(__file__).parent / "fixtures"
DAILY_XML = (FIXTURES / "ecb_daily_2026-12-14.xml").read_text()
API_CSV = (FIXTURES / "ecb_api_2026-05-01.csv").read_text()
TODAY = date(2026, 12, 14)


def fixed_clock() -> datetime:
    return datetime(2026, 12, 14, 15, 30, tzinfo=UTC)


def client_for(primary_status: int = 200) -> httpx.Client:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "www.ecb.europa.eu":
            if primary_status != 200:
                return httpx.Response(primary_status, text="Access Denied")
            return httpx.Response(200, text=DAILY_XML)
        return httpx.Response(200, text=API_CSV)

    return httpx.Client(transport=httpx.MockTransport(handler))


def run(
    storage: LocalStorage, client: httpx.Client, as_of: date = TODAY, run_id: str = "1"
) -> RunInfo:
    return run_pipeline(
        client=client,
        storage=storage,
        run_id=run_id,
        as_of=as_of,
        today=TODAY,
        fallback_on="network_errors",
        clock=fixed_clock,
    )


def test_successful_run_stores_history_and_status(tmp_path: Path) -> None:
    storage = LocalStorage(tmp_path)
    info = run(storage, client_for())

    assert info.outcome == "success"
    assert info.data_date == TODAY
    assert len(storage.load_history().records) == 1
    status = storage.load_status()
    assert status is not None
    assert status.last_success == info
    assert status.latest_data_date == TODAY
    assert status.history_records == 1


def test_failed_run_keeps_last_success(tmp_path: Path) -> None:
    storage = LocalStorage(tmp_path)
    first = run(storage, client_for(), run_id="1")
    second = run(storage, client_for(primary_status=403), run_id="2")

    assert second.outcome == "failure"
    assert second.error_type == "SourceHTTPError"
    assert second.error is not None and "HTTP 403" in second.error
    status = storage.load_status()
    assert status is not None
    assert status.last_run == second
    assert status.last_success == first
    assert status.history_records == 1


def test_holiday_replay_fails_with_no_new_data(tmp_path: Path) -> None:
    """The naive pipeline raises an alarm on a holiday: the false alarm to recognise."""
    storage = LocalStorage(tmp_path)
    info = run(storage, client_for(), as_of=date(2026, 5, 1))

    assert info.outcome == "failure"
    assert info.error_type == "NoNewData"
    assert info.data_date == date(2026, 4, 30)
    assert storage.load_history().records == []


def test_backfill_loads_each_published_day(tmp_path: Path) -> None:
    csv_range = (FIXTURES / "ecb_api_2026-12-07_2026-12-11.csv").read_text()
    client = httpx.Client(
        transport=httpx.MockTransport(lambda r: httpx.Response(200, text=csv_range))
    )
    storage = LocalStorage(tmp_path)
    run(storage, client_for())  # today's record and a status

    days = backfill(client=client, storage=storage, start=date(2026, 12, 7), end=date(2026, 12, 11))

    assert days == 5
    history = storage.load_history()
    assert [r.date.day for r in history.records] == [7, 8, 9, 10, 11, 14]
    assert all(len(r.rates) == 29 for r in history.records)
    status = storage.load_status()
    assert status is not None and status.history_records == 6
