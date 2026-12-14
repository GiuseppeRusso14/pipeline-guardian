"""Settings read from environment variables (see .env.example)."""

import os
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Literal, cast, get_args
from zoneinfo import ZoneInfo

from demo_pipeline.faults import FaultSwitches, UnknownFault, parse_faults
from demo_pipeline.sources import FallbackPolicy

# The ECB publishes in Frankfurt time: "today" for the pipeline is the date there, not in UTC.
ECB_TIMEZONE = ZoneInfo("Europe/Berlin")

StorageKind = Literal["local", "github"]


class ConfigError(Exception):
    """A setting is missing or invalid."""


def _choice(name: str, default: str, allowed: tuple[str, ...]) -> str:
    value = os.environ.get(name, default).strip() or default
    if value not in allowed:
        raise ConfigError(f"{name}={value!r}: expected one of {', '.join(allowed)}")
    return value


@dataclass(frozen=True)
class Settings:
    storage: StorageKind
    data_dir: Path
    repository: str | None
    data_branch: str
    github_token: str | None
    fallback_on: FallbackPolicy
    run_id: str
    faults: FaultSwitches

    @classmethod
    def from_env(cls) -> "Settings":
        storage = cast(StorageKind, _choice("PIPELINE_STORAGE", "local", get_args(StorageKind)))
        repository = os.environ.get("GITHUB_REPOSITORY") or None
        token = os.environ.get("GITHUB_TOKEN") or None
        if storage == "github" and not (repository and token):
            raise ConfigError("PIPELINE_STORAGE=github needs GITHUB_REPOSITORY and GITHUB_TOKEN")
        try:
            faults = FaultSwitches(parse_faults(os.environ.get("PIPELINE_FAULT")))
        except UnknownFault as exc:
            raise ConfigError(f"PIPELINE_FAULT: {exc}") from exc
        run_id = os.environ.get("GITHUB_RUN_ID") or "local-" + datetime.now().strftime(
            "%Y%m%dT%H%M%S"
        )
        return cls(
            storage=storage,
            data_dir=Path(os.environ.get("PIPELINE_DATA_DIR", "data")),
            repository=repository,
            data_branch=os.environ.get("PIPELINE_DATA_BRANCH", "data"),
            github_token=token,
            fallback_on=cast(
                FallbackPolicy,
                _choice("PIPELINE_FALLBACK_ON", "network_errors", get_args(FallbackPolicy)),
            ),
            run_id=run_id,
            faults=faults,
        )
