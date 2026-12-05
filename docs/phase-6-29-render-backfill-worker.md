# Phase 6.29 — Persistent Render historical backfill worker

## Motivation

The GitHub Actions scheduler remains a useful one-shot recovery path, but scheduled deliveries have been sparse. Historical market data therefore progressed too slowly even though the backfill task queue and checkpoints were persistent.

## Change

The long-lived Render paper service now starts a bounded historical backfill worker when all of these are true:
- paper scheduler is enabled;
- scheduler autostart is enabled;
- recent candle refresh is enabled.

The worker waits 60 seconds after startup, then runs one cycle every five minutes. Each cycle:
1. Refreshes the Bitbank JPY catalogue/status/tickers.
2. Considers scanner-eligible pairs only.
3. Checks full selector readiness; it does not use candle counts alone.
4. Builds the existing nine-complete-UTC-day task plan for pairs still missing history.
5. Processes at most 12 pair/date/timeframe tasks.
6. Uses the existing `paper_scheduler_jobs` task claims, retry interval, stale recovery, and exact timestamp persistence verification.

Readiness checks run with a concurrency limit of four. Backfill tasks themselves remain sequential and use public Bitbank GET requests only.

## Safety and coordination

- No live orders, private exchange API, forced paper entries, or risk-gate bypasses.
- The one-hour autonomous entry cadence and the 15-minute abandoned-entry recovery are unchanged.
- The existing GitHub Actions runner remains available as a second worker. Both workers use the same persistent per-task claims, so a pair/date/timeframe task is not processed twice concurrently.
- The Render worker is not started in the one-shot GitHub Actions process (`PAPER_POSITION_SCHEDULER_AUTOSTART=false`).
- The bounded 12-task budget is lower than the one-shot runner's 18-task budget to limit sustained exchange and database load.

## Verification

Regression tests verify scanner eligibility filtering, selector-readiness filtering, nine-day task generation, and the bounded 12-task cycle budget.
