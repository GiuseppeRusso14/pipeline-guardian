# Decision log

Each entry records a choice that is not obvious from the code: what was chosen, what else was possible, and why.

## Stage 0: demo pipeline

### D1. The demo pipeline uses ECB euro reference rates

**Chosen:** daily euro reference rates published by the European Central Bank.
**Alternatives:** any public API with daily data (weather, air quality, crypto prices).
**Why:** it has the same shape as the production pipeline that inspired the project (a scheduled fetch of a daily financial quote from a public source), it is published only on business days, which gives real false alarms on holidays, and the ECB offers two independent endpoints for the same data, which gives a real fallback.

### D2. Data lives on a `data` branch, written through the GitHub Contents API

**Chosen:** `history.json` and `status.json` on an orphan branch `data`, written with `PUT /repos/{owner}/{repo}/contents/{path}`.
**Alternatives:** commit to `main`; upload workflow artifacts; an external database or bucket.
**Why:** commits to `main` would bury the code history under one data commit per day. Artifacts expire and have no stable URL. An external store adds an account and a secret for no benefit. A branch keeps every version of the data, and `status.json` gets a stable public URL at `raw.githubusercontent.com`, which serves as the pipeline's status endpoint.
**Limit:** the Contents API returns file content inline only up to 1 MB. At about 1.5 KB per day, the history fits for roughly two years.

### D3. The fallback source is tried only on network errors, by default

**Chosen:** `PIPELINE_FALLBACK_ON=network_errors` by default; `any_error` also covers HTTP errors and format errors.
**Alternatives:** always fall back on any error.
**Why:** this is how the production pipeline behaved, and it explains a real incident: the CDN answered 403 to the runner, the code treated it as a final answer, and the fallback was never tried. The guardian should be able to find this and recommend `any_error`, citing the procedure.

### D4. Validation is deliberately naive

**Chosen:** check required currencies, number of currencies, positive values, and that the data is for the expected day. No business-day calendar, no comparison with previous days.
**Alternatives:** a smarter pipeline that knows holidays and flags jumps.
**Why:** a pipeline that diagnoses itself leaves nothing for the guardian to do. Many real pipelines stop at shape checks. As a result, a holiday produces a `NoNewData` failure (a false alarm to recognise), and an out-of-scale value is stored silently (an anomaly to detect).

### D5. "Today" is the date in Frankfurt, not in UTC

**Chosen:** the pipeline computes the expected day in `Europe/Berlin`.
**Why:** the ECB publishes on Frankfurt business days. Time zones caused a real bug in the production pipeline. With the run at 15:30 UTC the two dates coincide, but a manual run late in the evening would not.

### D6. Fault switches reproduce symptoms only, and leave no trace

**Chosen:** faults are enabled by `PIPELINE_FAULT` and act at four hooks (HTTP transport to the primary source, GitHub token, history loading, value transformation). Nothing is logged about them. In GitHub Actions the value comes from a repository secret, which the logs show as `***`.
**Alternatives:** a `--fault` flag or a workflow input.
**Why:** the guardian must find the cause from evidence, as in a real incident. A flag or an input would appear in the logs or in the run metadata and give the answer away. The secret must always be set, to `none` when no fault is active: if it were deleted, the empty value in the step's environment would differ from `***` and reveal when a fault is on.

### D7. Holidays are reproduced by replaying a past day, not by a fault switch

**Chosen:** `demo-pipeline run --as-of 2026-05-01` (or the `as_of` input of the workflow) replays a TARGET holiday against the Data Portal API.
**Alternatives:** a `holiday` fault that makes the source return the previous day.
**Why:** a holiday is not a fault: for the guardian's reasoning to be right, the day really has to be a holiday. Replay is also a normal production feature (re-running a given day). Real holidays will also occur on their own: 25 December 2026 and 1 January 2027 fall on weekdays.

### D8. 60-second timeout for the fallback source

**Chosen:** 20 s for the primary source, 60 s for the Data Portal API.
**Why:** observed on 2026-12-14: the first request to the Data Portal API took more than 20 s, the following ones about 0.2 s. With the default timeout the fallback failed exactly when it was needed.

### D9. A `backfill` command

**Chosen:** `demo-pipeline backfill --from DATE` loads every published day in a range from the Data Portal API.
**Why:** to seed the history, so that an out-of-scale value has something to be compared with, and to restore the history after the `history_lost` fault.

## Open

### O1. How to provoke a late start

The production pipeline suffered GitHub cron delays of 5–7 hours. The symptom: at check time today's data is missing, and the run that eventually happens was created hours after its schedule. GitHub's scheduler cannot be made late on purpose. Options:

1. **Skip and catch up.** With the fault on, the scheduled run skips its work, and a second scheduled slot a few hours later does it. The catch-up slot runs every day and is a no-op when data is already there, which is also a sensible production pattern. Cost: one short extra run per day in the run list.
2. **Wait inside the job.** The run starts on time and sleeps for hours before fetching. Cheap, but the evidence differs from a late cron: the run is created on time and lasts for hours.
3. **Only in recorded scenarios.** Leave it out of the live pipeline and cover it with recorded scenarios in stage 6. Honest, but it misses the stage 0 goal of provoking every fault on command.
