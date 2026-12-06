# Phase 6.34 — GitHub Actions-triggered bounded market-data backfill

## Current trigger

The production backfill trigger is the dedicated public-repository GitHub Actions workflow. Its schedule runs every five minutes using the standard GitHub cron expression:
`.github/workflows/market-data-backfill.yml`

It runs on a five-minute schedule and can also be run manually. The Render setting
`BACKFILL_GITHUB_ACTIONS_MODE=true` selects this trigger and disables the in-process
backfill loop. This avoids depending on the failed Supabase `pg_cron` job launcher.

## Authentication

The endpoint `POST /api/v1/market-data/backfill/cycle` accepts a trigger only when all
of the following checks pass:

- `X-GitHub-Run-ID` is a numeric run ID.
- `X-GitHub-Token` is the short-lived token from the current GitHub Actions workflow.
- The GitHub API confirms that the run belongs to `sannypro/sanny-crypto-ai-trader`.
- The workflow path is exactly `.github/workflows/market-data-backfill.yml`.
- The run event is `schedule`, `workflow_dispatch`, or the post-merge `push` smoke run.
- The run is still in progress and its branch is `main`.

No permanent GitHub credential is stored in Render or Supabase. The workflow token is
short-lived and has only Actions-read and Contents-read permissions.

## Fast acknowledgement and execution

A full 43-pair historical-readiness scan and exchange batch can outlast a webhook HTTP
timeout. Each five-minute cycle now inspects a deterministic rotating window of at most
four eligible history candidates (with readiness concurrency one), so the 43-pair universe
is covered over successive cycles without monopolizing the two-connection Supavisor pool.
The signed endpoint therefore:

1. Verifies the GitHub run and current backfill mode.
2. Checks whether a local cycle is already active.
3. Returns HTTP `202 Accepted` immediately with a run ID and the 12-task batch limit.
4. Executes one bounded worker cycle as a tracked application task.
5. Logs a safe completion/failure summary with task counts.
6. Cancels and awaits the tracked task during app shutdown so the persistent task
   claims can be recovered by a later cycle.

A duplicate trigger while a local cycle is active receives HTTP 202 with
`status=already_running`; it does not create a second cycle. The database's persistent
per-task claims remain the cross-process protection if a workflow retry overlaps a
rolling deployment or another worker.

## Backfill safety

- One cycle inspects at most four rotating history candidates and processes at most 12 pair/date/timeframe tasks.
- The task queue remains resumable and verifies exact persisted candle timestamps.
- The universe includes all enabled, normally trading JPY pairs, even where a pair is
  rejected for trading because of turnover or spread.
- Disabled, halted, or order-suspended pairs are excluded.
- Only public Bitbank market-data GET requests are used.
- This worker never calls the private Bitbank account API, creates paper fills, changes
  cash or positions, sends exchange orders, or enables live trading.
- Trade eligibility, strategy rules, freshness/history requirements and risk gates are
  unchanged.

## Supabase Cron note

The earlier Supabase HMAC/pg_net implementation in
`PHASE_6_32_SUPABASE_CRON_BACKFILL.md` is a historical design. Its first production
invocations failed before dispatch because of `pg_cron` job-startup timeouts; a later
manual pg_net request timed out while waiting for the long HTTP response. The GitHub
Actions mode supersedes it. The legacy scheduled database job still needs to be
explicitly deactivated after verifying that the GitHub Actions schedule successfully
triggers a 202 response and completes a bounded cycle.

## Production acceptance

Do not mark Stage 8.3 complete merely because the GitHub workflow is enabled. Verify:

- Render startup preflight reports GitHub Actions mode enabled and the local worker loop
  disabled.
- A scheduled workflow gets HTTP 202 and is accepted only after the run verification
  succeeds.
- Render logs record the background cycle's completion state and bounded task counts.
- Supabase task checkpoints show a new task batch was attempted and only completed
  tasks with exact timestamps are marked completed.
- A duplicate workflow delivery during an active cycle does not start another batch.
- Paper order/fill/position tables remain untouched by the market-data backfill.
