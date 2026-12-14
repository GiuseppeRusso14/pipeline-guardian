"""Data shapes shared by the pipeline steps and stored as JSON."""

from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, Field

SourceName = Literal["ecb-daily-xml", "ecb-data-api"]
Outcome = Literal["success", "failure"]
# The scheduled workflow has two slots: "main", and "catchup" a few hours later,
# which does the work only if the main slot left today's data missing.
Slot = Literal["main", "catchup"]


class DailyRates(BaseModel):
    """Euro reference rates of one day: units of `currency` per 1 EUR."""

    date: date
    source: SourceName
    rates: dict[str, float]


class HistoryRecord(BaseModel):
    date: date
    source: SourceName
    fetched_at: datetime
    rates: dict[str, float]


class History(BaseModel):
    base_currency: Literal["EUR"] = "EUR"
    records: list[HistoryRecord] = Field(default_factory=list)

    def latest(self) -> HistoryRecord | None:
        return max(self.records, key=lambda r: r.date, default=None)

    def upsert(self, record: HistoryRecord) -> None:
        """Insert the record, replacing any existing one for the same date; keep dates sorted."""
        self.records = [r for r in self.records if r.date != record.date]
        self.records.append(record)
        self.records.sort(key=lambda r: r.date)


class RunInfo(BaseModel):
    """What one execution of the pipeline did. Written to status.json on every run."""

    run_id: str
    as_of: date
    started_at: datetime
    finished_at: datetime
    outcome: Outcome
    source: SourceName | None = None
    data_date: date | None = None
    error_type: str | None = None
    error: str | None = None


class Status(BaseModel):
    """The pipeline's status endpoint: last run, last success, size of the history."""

    pipeline: Literal["ecb-euro-reference-rates"] = "ecb-euro-reference-rates"
    last_run: RunInfo
    last_success: RunInfo | None = None
    latest_data_date: date | None = None
    history_records: int = 0
