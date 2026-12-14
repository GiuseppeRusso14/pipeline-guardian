import base64
import json
from datetime import UTC, date, datetime
from pathlib import Path

import httpx
import pytest

from demo_pipeline.models import History, HistoryRecord
from demo_pipeline.storage import GitHubStorage, LocalStorage, StorageError


def record(day: date, usd: float = 1.07) -> HistoryRecord:
    return HistoryRecord(
        date=day,
        source="ecb-daily-xml",
        fetched_at=datetime(2026, 12, 14, 15, 30, tzinfo=UTC),
        rates={"USD": usd},
    )


def test_history_upsert_replaces_same_date_and_sorts() -> None:
    history = History()
    history.upsert(record(date(2026, 12, 14)))
    history.upsert(record(date(2026, 12, 11)))
    history.upsert(record(date(2026, 12, 14), usd=1.08))
    assert [r.date for r in history.records] == [date(2026, 12, 11), date(2026, 12, 14)]
    latest = history.latest()
    assert latest is not None
    assert latest.rates["USD"] == 1.08


def test_local_storage_round_trip(tmp_path: Path) -> None:
    storage = LocalStorage(tmp_path / "data")
    assert storage.load_history().records == []
    assert storage.load_status() is None

    history = History()
    history.upsert(record(date(2026, 12, 14)))
    storage.save_history(history, "update")
    assert storage.load_history() == history


class FakeContentsAPI:
    """Just enough of the GitHub Contents API to test GitHubStorage."""

    def __init__(self, token: str = "good-token") -> None:
        self.token = token
        self.files: dict[str, tuple[str, str]] = {}  # path -> (content, sha)
        self.puts: list[dict[str, str]] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        if request.headers["Authorization"] != f"Bearer {self.token}":
            return httpx.Response(401, json={"message": "Bad credentials"})
        path = request.url.path.split("/contents/")[1]
        if request.method == "GET":
            if path not in self.files:
                return httpx.Response(404, json={"message": "Not Found"})
            content, sha = self.files[path]
            encoded = base64.b64encode(content.encode()).decode()
            return httpx.Response(200, json={"content": encoded, "sha": sha})
        body = json.loads(request.content)
        self.puts.append(body)
        if path in self.files and body.get("sha") != self.files[path][1]:
            return httpx.Response(409, json={"message": "sha does not match"})
        new_sha = f"sha{len(self.puts)}"
        self.files[path] = (base64.b64decode(body["content"]).decode(), new_sha)
        return httpx.Response(200, json={"content": {"sha": new_sha}})


def github_storage(api: FakeContentsAPI, token: str = "good-token") -> GitHubStorage:
    client = httpx.Client(transport=httpx.MockTransport(api))
    return GitHubStorage(client, "owner/repo", "data", token)


def test_github_storage_creates_then_updates_files() -> None:
    api = FakeContentsAPI()
    storage = github_storage(api)
    history = History()
    history.upsert(record(date(2026, 12, 11)))
    storage.save_history(history, "first")
    assert "sha" not in api.puts[0]

    history.upsert(record(date(2026, 12, 14)))
    github_storage(api).save_history(history, "second")  # a new run, sha not cached
    assert api.puts[1]["sha"] == "sha1"
    assert api.puts[1]["branch"] == "data"
    assert len(github_storage(api).load_history().records) == 2


def test_github_storage_reports_bad_credentials() -> None:
    storage = github_storage(FakeContentsAPI(), token="expired-token")
    with pytest.raises(StorageError, match="401 Bad credentials"):
        storage.load_history()


def test_github_storage_reads_a_missing_file_once() -> None:
    api = FakeContentsAPI()
    gets: list[str] = []

    def counting(request: httpx.Request) -> httpx.Response:
        if request.method == "GET":
            gets.append(request.url.path)
        return api(request)

    client = httpx.Client(transport=httpx.MockTransport(counting))
    storage = GitHubStorage(client, "owner/repo", "data", "good-token")
    history = storage.load_history()
    storage.save_history(history, "first")
    assert len(gets) == 1
