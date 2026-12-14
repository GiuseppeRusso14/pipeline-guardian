# pipeline-guardian

[![CI](https://github.com/GiuseppeRusso14/pipeline-guardian/actions/workflows/ci.yml/badge.svg)](https://github.com/GiuseppeRusso14/pipeline-guardian/actions/workflows/ci.yml)

An agent system that watches data pipelines and automations. When a run fails, or data is missing or anomalous, it collects evidence with read-only tools, looks up similar incidents and runbooks, and writes a structured diagnosis: failure category, cause, evidence, confidence, and recommended action. A second agent checks that the evidence supports the diagnosis.

It must also recognise when nothing is wrong: on a holiday the source publishes nothing, and that is not a failure.

## Status

| Stage | Content | State |
|---|---|---|
| 0 | Project setup, demo pipeline with fault switches | **in progress** |
| 1 | LLM via API, structured diagnosis of a failed run's log | planned |
| 2 | Agent with tool calling, human approval for the one write action | planned |
| 3 | RAG over runbooks and past incidents (Qdrant) | planned |
| 4 | MCP server | planned |
| 5 | Multi-agent system with LangGraph: triage, investigator, reviewer, reporter | planned |
| 6 | Evaluation on recorded failure scenarios, comparison across models | planned |
| 7 | Docker Compose, architecture notes, use on a real pipeline | planned |

## The demo pipeline

To have something real to watch, the repository contains a small production-shaped pipeline: the daily [euro reference exchange rates](https://www.ecb.europa.eu/stats/policy_and_exchange_rates/euro_reference_exchange_rates/html/index.en.html) published by the European Central Bank on every TARGET business day.

```
ECB daily XML ─────────┐             ┌─> history.json ─┐
                       ├─> validate ─┤                 ├─> `data` branch (GitHub Contents API)
ECB Data API (fallback)┘             └─> status.json ──┘
```

- **Acquisition:** the daily XML file; on network errors, the ECB Data Portal API as fallback ([D3](docs/decisions.md#d3-the-fallback-source-is-tried-only-on-network-errors-by-default)).
- **Validation:** required currencies, number of currencies, positive values, expected date. Deliberately naive ([D4](docs/decisions.md#d4-validation-is-deliberately-naive)).
- **Storage:** JSON history and status on the `data` branch ([D2](docs/decisions.md#d2-data-lives-on-a-data-branch-written-through-the-github-contents-api)). Status endpoint: [`status.json`](https://raw.githubusercontent.com/GiuseppeRusso14/pipeline-guardian/data/status.json).
- **Schedule:** GitHub Actions, weekdays at 15:30 UTC, after the ECB publishes.

### Run it locally

Requires [uv](https://docs.astral.sh/uv/).

```sh
uv sync
uv run demo-pipeline run                      # today's rates, into ./data
uv run demo-pipeline run --as-of 2026-05-01   # replay a past day (here a TARGET holiday)
uv run demo-pipeline backfill --from 2026-11-01
uv run demo-pipeline status
```

Settings are environment variables: see [`.env.example`](.env.example).

### Fault switches

Each switch reproduces a failure seen in a real production pipeline. It produces only the symptoms, with no trace in the logs, so the guardian has to find the cause from evidence ([D6](docs/decisions.md#d6-fault-switches-reproduce-symptoms-only-and-leave-no-trace)).

| `PIPELINE_FAULT` | What happens | Real-world counterpart |
|---|---|---|
| `source_403` | The primary source answers 403 with a CDN block page; the fallback is not tried | CDN blocking the runner's IP addresses |
| `source_timeout` | The primary source does not answer; the fallback takes over | Source down |
| `format_change` | The primary source's XML changes structure | Parsing errors after a source redesign |
| `history_lost` | The run starts from an empty history and overwrites it | Data lost in a new deploy |
| `bad_secret` | The token used to write data is invalid; GitHub answers 401 | Expired or wrong secret |
| `out_of_range` | Values are stored 100× too large; validation lets them through | A wrong calculation formula |
| `--as-of <holiday>` | No new data, the run fails with `NoNewData` | A false alarm to recognise |
| late start | not implemented yet ([O1](docs/decisions.md#o1-how-to-provoke-a-late-start)) | GitHub cron running 5–7 hours late |

Locally: `PIPELINE_FAULT=source_403 uv run demo-pipeline run`. Several faults can be combined, comma separated.

On GitHub Actions the value comes from the repository secret `PIPELINE_FAULT`. Keep it set to `none` when no fault is active:

```sh
gh secret set PIPELINE_FAULT --body source_403   # enable a fault
gh workflow run pipeline.yml                     # run now instead of waiting for the schedule
gh secret set PIPELINE_FAULT --body none         # back to normal
gh workflow run pipeline.yml -f command=backfill # restore the history after history_lost
```

## Development

```sh
uv run ruff check && uv run ruff format --check && uv run mypy && uv run pytest
```

Tests never call the network: they use recorded ECB responses from `tests/fixtures/`.

Design choices and their alternatives are in [`docs/decisions.md`](docs/decisions.md).

## License

[MIT](LICENSE)
