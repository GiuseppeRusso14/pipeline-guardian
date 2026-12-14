"""The two scheduled slots, and the late_start fault that empties the main one."""

from datetime import UTC, date, datetime
from pathlib import Path

import pytest

from demo_pipeline.cli import main
from demo_pipeline.faults import FaultSwitches
from demo_pipeline.models import RunInfo, Status
from demo_pipeline.pipeline import data_is_current
from demo_pipeline.storage import LocalStorage


def status_with_latest(latest: date) -> Status:
    run = RunInfo(
        run_id="1",
        as_of=latest,
        started_at=datetime(2026, 12, 14, 15, 30, tzinfo=UTC),
        finished_at=datetime(2026, 12, 14, 15, 31, tzinfo=UTC),
        outcome="success",
    )
    return Status(last_run=run, last_success=run, latest_data_date=latest, history_records=1)


def test_late_start_empties_only_the_main_slot() -> None:
    faults = FaultSwitches(frozenset({"late_start"}))
    assert faults.skips("main")
    assert not faults.skips("catchup")
    assert not FaultSwitches().skips("main")


def test_data_is_current(tmp_path: Path) -> None:
    storage = LocalStorage(tmp_path)
    assert not data_is_current(storage, date(2026, 12, 14))
    storage.save_status(status_with_latest(date(2026, 12, 11)), "seed")
    assert not data_is_current(storage, date(2026, 12, 14))
    storage.save_status(status_with_latest(date(2026, 12, 14)), "seed")
    assert data_is_current(storage, date(2026, 12, 14))


@pytest.fixture
def local_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> LocalStorage:
    monkeypatch.setenv("PIPELINE_STORAGE", "local")
    monkeypatch.setenv("PIPELINE_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("PIPELINE_FAULT", "none")
    return LocalStorage(tmp_path)


def test_main_slot_with_late_start_does_nothing(
    local_env: LocalStorage, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PIPELINE_FAULT", "late_start")
    assert main(["run", "--slot", "main"]) == 0
    assert local_env.load_status() is None


def test_catchup_slot_does_nothing_when_data_is_current(local_env: LocalStorage) -> None:
    current = status_with_latest(date(2100, 1, 1))
    local_env.save_status(current, "seed")
    assert main(["run", "--slot", "catchup"]) == 0
    assert local_env.load_status() == current
