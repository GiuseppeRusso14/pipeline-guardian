"""One execution of the pipeline: acquire, validate, store, report status."""

import logging
from collections.abc import Callable
from datetime import UTC, date, datetime

import httpx

from demo_pipeline.faults import FaultSwitches
from demo_pipeline.models import HistoryRecord, RunInfo, Status
from demo_pipeline.sources import FallbackPolicy, acquire, fetch_range
from demo_pipeline.storage import Storage
from demo_pipeline.validate import validate

log = logging.getLogger(__name__)

Clock = Callable[[], datetime]
NO_FAULTS = FaultSwitches()


def utc_now() -> datetime:
    return datetime.now(UTC)


def run_pipeline(
    *,
    client: httpx.Client,
    storage: Storage,
    run_id: str,
    as_of: date,
    today: date,
    fallback_on: FallbackPolicy,
    faults: FaultSwitches = NO_FAULTS,
    clock: Clock = utc_now,
) -> RunInfo:
    """Run once and return what happened. Never raises: failures are reported in the result."""
    started_at = clock()
    log.info("Run %s started for %s", run_id, as_of)
    source = None
    data_date = None
    try:
        rates = acquire(client, as_of, today, fallback_on)
        source, data_date = rates.source, rates.date
        log.info("Got %d rates for %s from %s", len(rates.rates), rates.date, rates.source)
        rates = faults.rates(rates)

        validate(rates, as_of)
        log.info("Validation passed")

        history = storage.load_history()
        log.info("Loaded history: %d records", len(history.records))
        history.upsert(
            HistoryRecord(
                date=rates.date, source=rates.source, fetched_at=started_at, rates=rates.rates
            )
        )
        storage.save_history(history, f"Update history for {rates.date}")
        info = RunInfo(
            run_id=run_id,
            as_of=as_of,
            started_at=started_at,
            finished_at=clock(),
            outcome="success",
            source=source,
            data_date=data_date,
        )
        _save_status(storage, info, history_records=len(history.records), latest=rates.date)
        log.info("Run %s succeeded: history has %d records", run_id, len(history.records))
        return info
    except Exception as exc:
        log.error("Run %s failed: %s: %s", run_id, type(exc).__name__, exc)
        info = RunInfo(
            run_id=run_id,
            as_of=as_of,
            started_at=started_at,
            finished_at=clock(),
            outcome="failure",
            source=source,
            data_date=data_date,
            error_type=type(exc).__name__,
            error=str(exc),
        )
        try:
            _save_status(storage, info)
        except Exception as status_exc:
            log.error("Could not write status: %s: %s", type(status_exc).__name__, status_exc)
        return info


def data_is_current(storage: Storage, as_of: date) -> bool:
    """Whether the stored data already covers `as_of` (the catch-up slot then does nothing)."""
    status = storage.load_status()
    return bool(status and status.latest_data_date and status.latest_data_date >= as_of)


def _save_status(
    storage: Storage,
    info: RunInfo,
    history_records: int | None = None,
    latest: date | None = None,
) -> None:
    """Write status.json, carrying over what a failed run does not know."""
    previous = storage.load_status()
    if info.outcome == "success":
        last_success: RunInfo | None = info
    else:
        last_success = previous.last_success if previous else None
    if history_records is None:
        history_records = previous.history_records if previous else 0
    if latest is None:
        latest = previous.latest_data_date if previous else None
    status = Status(
        last_run=info,
        last_success=last_success,
        latest_data_date=latest,
        history_records=history_records,
    )
    storage.save_status(status, f"Update status: run {info.run_id} {info.outcome}")


def backfill(
    *, client: httpx.Client, storage: Storage, start: date, end: date, clock: Clock = utc_now
) -> int:
    """Load every published day from `start` to `end` into the history. Returns the day count.

    Used to seed the history, and to restore it after a loss. Raises on any error.
    """
    days = fetch_range(client, start, end)
    fetched_at = clock()
    history = storage.load_history()
    for rates in days:
        validate(rates, rates.date)
        history.upsert(
            HistoryRecord(
                date=rates.date, source=rates.source, fetched_at=fetched_at, rates=rates.rates
            )
        )
    storage.save_history(history, f"Backfill history from {start} to {end}")
    status = storage.load_status()
    if status is not None:
        latest = history.latest()
        status = status.model_copy(
            update={
                "history_records": len(history.records),
                "latest_data_date": latest.date if latest else None,
            }
        )
        storage.save_status(status, "Update status after backfill")
    log.info("Backfilled %d days; history has %d records", len(days), len(history.records))
    return len(days)
