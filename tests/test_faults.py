"""Each fault switch must produce the symptom of the real failure it stands for."""

from datetime import UTC, date, datetime
from pathlib import Path

import httpx
import pytest

from demo_pipeline.faults import ALL_FAULTS, FaultSwitches, UnknownFault, parse_faults
from demo_pipeline.models import RunInfo
from demo_pipeline.pipeline import run_pipeline
from demo_pipeline.sources import FallbackPolicy
from demo_pipeline.storage import GitHubStorage, LocalStorage, Storage

from .test_storage import FakeContentsAPI

FIXTURES = Path(__file__).parent / "fixtures"
DAILY_XML = (FIXTURES / "ecb_daily_2026-12-14.xml").read_text()
API_CSV = (FIXTURES / "ecb_api_2026-05-01.csv").read_text().replace("2026-04-30", "2026-12-14")
TODAY = date(2026, 12, 14)


def fake_sources(request: httpx.Request) -> httpx.Response:
    if request.url.host == "www.ecb.europa.eu":
        return httpx.Response(200, text=DAILY_XML)
    return httpx.Response(200, text=API_CSV)


def run_with(
    *names: str,
    storage: Storage | None = None,
    tmp_path: Path | None = None,
    fallback_on: FallbackPolicy = "network_errors",
) -> RunInfo:
    faults = FaultSwitches(parse_faults(",".join(names)))
    transport = faults.transport(httpx.MockTransport(fake_sources))
    with httpx.Client(transport=transport) as client:
        if storage is None:
            assert tmp_path is not None
            storage = LocalStorage(tmp_path)
        return run_pipeline(
            client=client,
            storage=faults.storage(storage),
            run_id="test",
            as_of=TODAY,
            today=TODAY,
            fallback_on=fallback_on,
            faults=faults,
            clock=lambda: datetime(2026, 12, 14, 15, 30, tzinfo=UTC),
        )


def test_parse_faults() -> None:
    assert parse_faults(None) == frozenset()
    assert parse_faults("none") == frozenset()
    assert parse_faults(" source_403 , history_lost") == {"source_403", "history_lost"}
    assert parse_faults(",".join(ALL_FAULTS)) == set(ALL_FAULTS)
    with pytest.raises(UnknownFault, match="typo"):
        parse_faults("typo")


def test_no_fault_succeeds(tmp_path: Path) -> None:
    assert run_with(tmp_path=tmp_path).outcome == "success"


def test_source_403_fails_without_trying_the_fallback(tmp_path: Path) -> None:
    info = run_with("source_403", tmp_path=tmp_path)
    assert info.outcome == "failure"
    assert info.error is not None and "HTTP 403" in info.error and "Access Denied" in info.error


def test_source_403_is_recovered_when_fallback_allows_it(tmp_path: Path) -> None:
    info = run_with("source_403", tmp_path=tmp_path, fallback_on="any_error")
    assert info.outcome == "success"
    assert info.source == "ecb-data-api"


def test_source_timeout_is_recovered_by_the_fallback(tmp_path: Path) -> None:
    info = run_with("source_timeout", tmp_path=tmp_path)
    assert info.outcome == "success"
    assert info.source == "ecb-data-api"


def test_format_change_is_a_format_error(tmp_path: Path) -> None:
    info = run_with("format_change", tmp_path=tmp_path)
    assert info.outcome == "failure"
    assert info.error_type == "SourceFormatError"


def test_history_lost_leaves_a_single_record(tmp_path: Path) -> None:
    storage = LocalStorage(tmp_path)
    run_with(storage=storage)  # yesterday's history, in effect
    other_day = storage.load_history()
    other_day.records[0].date = date(2026, 12, 11)
    storage.save_history(other_day, "seed")
    assert len(storage.load_history().records) == 1

    info = run_with("history_lost", storage=storage)
    assert info.outcome == "success"  # nothing fails: the loss goes unnoticed
    assert [r.date for r in storage.load_history().records] == [TODAY]


def test_bad_secret_is_rejected_by_github() -> None:
    faults = FaultSwitches(parse_faults("bad_secret"))
    api = FakeContentsAPI(token="the-real-token")
    client = httpx.Client(transport=httpx.MockTransport(api))
    storage = GitHubStorage(client, "owner/repo", "data", faults.token("the-real-token"))
    info = run_with("bad_secret", storage=storage)
    assert info.outcome == "failure"
    assert info.error_type == "StorageError"
    assert info.error is not None and "401 Bad credentials" in info.error


def test_out_of_range_values_are_stored(tmp_path: Path) -> None:
    storage = LocalStorage(tmp_path)
    info = run_with("out_of_range", storage=storage)
    assert info.outcome == "success"  # the naive validation lets it through
    latest = storage.load_history().latest()
    assert latest is not None
    assert latest.rates["USD"] == pytest.approx(107.54)
