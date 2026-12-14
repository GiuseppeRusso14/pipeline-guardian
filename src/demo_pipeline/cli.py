"""Command line: `demo-pipeline run` and `demo-pipeline status`."""

import argparse
import logging
import sys
import time
from datetime import date, datetime, timedelta

import httpx

from demo_pipeline.config import ECB_TIMEZONE, ConfigError, Settings
from demo_pipeline.pipeline import backfill, run_pipeline
from demo_pipeline.storage import GitHubStorage, LocalStorage, Storage

USER_AGENT = "pipeline-guardian-demo/0.1"


def setup_logging() -> None:
    formatter = logging.Formatter(
        "%(asctime)s %(levelname)-7s %(name)s: %(message)s", datefmt="%Y-%m-%dT%H:%M:%SZ"
    )
    formatter.converter = time.gmtime  # log timestamps in UTC
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(formatter)
    logging.basicConfig(level=logging.INFO, handlers=[handler])
    logging.getLogger("httpx").setLevel(logging.WARNING)


def make_storage(settings: Settings, client: httpx.Client) -> Storage:
    if settings.storage == "github":
        assert settings.repository and settings.github_token  # checked in Settings.from_env
        storage: Storage = GitHubStorage(
            client,
            settings.repository,
            settings.data_branch,
            settings.faults.token(settings.github_token),
        )
    else:
        storage = LocalStorage(settings.data_dir)
    return settings.faults.storage(storage)


def cmd_run(settings: Settings, as_of: date | None) -> int:
    today = datetime.now(ECB_TIMEZONE).date()
    as_of = as_of or today
    if as_of > today:
        print(f"--as-of {as_of} is in the future (today is {today})", file=sys.stderr)
        return 2
    transport = settings.faults.transport(httpx.HTTPTransport())
    with httpx.Client(
        transport=transport, timeout=20, headers={"User-Agent": USER_AGENT}
    ) as client:
        info = run_pipeline(
            client=client,
            storage=make_storage(settings, client),
            run_id=settings.run_id,
            as_of=as_of,
            today=today,
            fallback_on=settings.fallback_on,
            faults=settings.faults,
        )
    return 0 if info.outcome == "success" else 1


def cmd_backfill(settings: Settings, start: date | None, end: date | None) -> int:
    end = end or datetime.now(ECB_TIMEZONE).date()
    start = start or end - timedelta(days=30)
    if start > end:
        print(f"--from {start} is after --to {end}", file=sys.stderr)
        return 2
    with httpx.Client(timeout=20, headers={"User-Agent": USER_AGENT}) as client:
        storage = make_storage(settings, client)
        try:
            backfill(client=client, storage=storage, start=start, end=end)
        except Exception as exc:
            logging.getLogger(__name__).error("Backfill failed: %s: %s", type(exc).__name__, exc)
            return 1
    return 0


def cmd_status(settings: Settings) -> int:
    with httpx.Client(timeout=20, headers={"User-Agent": USER_AGENT}) as client:
        status = make_storage(settings, client).load_status()
    if status is None:
        print("No status yet: the pipeline has never run.", file=sys.stderr)
        return 1
    print(status.model_dump_json(indent=2))
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="demo-pipeline", description="Daily ECB euro reference rates."
    )
    commands = parser.add_subparsers(dest="command", required=True)
    run = commands.add_parser("run", help="fetch, validate and store today's rates")
    run.add_argument(
        "--as-of",
        type=date.fromisoformat,
        help="replay a past day (YYYY-MM-DD) instead of today",
    )
    fill = commands.add_parser("backfill", help="load past days into the history")
    fill.add_argument("--from", dest="start", type=date.fromisoformat, help="default: 30 days ago")
    fill.add_argument("--to", dest="end", type=date.fromisoformat, help="default: today")
    commands.add_parser("status", help="print the last run and the last success")
    args = parser.parse_args(argv)

    setup_logging()
    try:
        settings = Settings.from_env()
    except ConfigError as exc:
        print(f"Configuration error: {exc}", file=sys.stderr)
        return 2
    if args.command == "run":
        return cmd_run(settings, args.as_of)
    if args.command == "backfill":
        return cmd_backfill(settings, args.start, args.end)
    return cmd_status(settings)


if __name__ == "__main__":
    sys.exit(main())
