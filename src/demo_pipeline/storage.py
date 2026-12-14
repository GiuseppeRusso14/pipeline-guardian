"""Where the pipeline keeps history.json and status.json.

LocalStorage writes to a folder, for development and tests.
GitHubStorage writes to a branch of the repository through the REST API (Contents API),
so that the scheduled run on GitHub Actions persists data between runs, and the file
status.json is served over HTTP at raw.githubusercontent.com: the pipeline's status endpoint.
"""

import base64
import logging
from pathlib import Path
from typing import Any, Protocol

import httpx

from demo_pipeline.models import History, Status

log = logging.getLogger(__name__)

HISTORY_FILE = "history.json"
STATUS_FILE = "status.json"


class StorageError(Exception):
    """Data could not be read or written."""


class Storage(Protocol):
    def load_history(self) -> History: ...
    def save_history(self, history: History, message: str) -> None: ...
    def load_status(self) -> Status | None: ...
    def save_status(self, status: Status, message: str) -> None: ...


class LocalStorage:
    def __init__(self, directory: Path) -> None:
        self.directory = directory

    def _read(self, name: str) -> str | None:
        path = self.directory / name
        return path.read_text() if path.exists() else None

    def _write(self, name: str, text: str) -> None:
        self.directory.mkdir(parents=True, exist_ok=True)
        (self.directory / name).write_text(text)

    def load_history(self) -> History:
        text = self._read(HISTORY_FILE)
        return History.model_validate_json(text) if text else History()

    def save_history(self, history: History, message: str) -> None:
        self._write(HISTORY_FILE, history.model_dump_json(indent=2) + "\n")

    def load_status(self) -> Status | None:
        text = self._read(STATUS_FILE)
        return Status.model_validate_json(text) if text else None

    def save_status(self, status: Status, message: str) -> None:
        self._write(STATUS_FILE, status.model_dump_json(indent=2) + "\n")


class GitHubStorage:
    """Files on a branch, read and written with the GitHub Contents API.

    Note: the Contents API returns file content inline only up to 1 MB. At about 1.5 KB
    per day the history stays below that for roughly two years.
    """

    API = "https://api.github.com"

    def __init__(self, client: httpx.Client, repository: str, branch: str, token: str) -> None:
        self.client = client
        self.repository = repository
        self.branch = branch
        self.headers = {
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
        }
        self._shas: dict[str, str | None] = {}  # None: known not to exist yet

    def _url(self, name: str) -> str:
        return f"{self.API}/repos/{self.repository}/contents/{name}"

    def _check(self, response: httpx.Response, action: str) -> None:
        if response.is_error:
            try:
                detail = response.json().get("message", response.text)
            except ValueError:
                detail = response.text
            raise StorageError(f"GitHub API {action} failed: HTTP {response.status_code} {detail}")

    def _read(self, name: str) -> str | None:
        response = self.client.get(
            self._url(name), params={"ref": self.branch}, headers=self.headers
        )
        if response.status_code == 404:
            log.info("%s not found on branch %s", name, self.branch)
            self._shas[name] = None
            return None
        self._check(response, f"read of {name}")
        payload: dict[str, Any] = response.json()
        self._shas[name] = payload["sha"]
        return base64.b64decode(payload["content"]).decode()

    def _write(self, name: str, text: str, message: str) -> None:
        if name not in self._shas:
            self._read(name)  # learn the current sha, needed to update an existing file
        body: dict[str, str] = {
            "message": message,
            "content": base64.b64encode(text.encode()).decode(),
            "branch": self.branch,
        }
        sha = self._shas[name]
        if sha is not None:
            body["sha"] = sha
        response = self.client.put(self._url(name), json=body, headers=self.headers)
        self._check(response, f"write of {name}")
        self._shas[name] = response.json()["content"]["sha"]
        log.info("Wrote %s to branch %s", name, self.branch)

    def load_history(self) -> History:
        text = self._read(HISTORY_FILE)
        return History.model_validate_json(text) if text else History()

    def save_history(self, history: History, message: str) -> None:
        self._write(HISTORY_FILE, history.model_dump_json(indent=2) + "\n", message)

    def load_status(self) -> Status | None:
        text = self._read(STATUS_FILE)
        return Status.model_validate_json(text) if text else None

    def save_status(self, status: Status, message: str) -> None:
        self._write(STATUS_FILE, status.model_dump_json(indent=2) + "\n", message)
