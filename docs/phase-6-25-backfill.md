# Phase 6.25 — Historical candle backfill

## Scope

Build historical Bitbank candle coverage for active JPY pairs without relaxing selection readiness, paper risk checks, or live-trading safeguards.

## Readiness requirements

The current selection gate requires 9,600 closed 1-minute candles, 1,920 5-minute candles, 640 15-minute candles, at least 9,585 minutes of common timeframe overlap, no large timestamp gaps, valid OHLC values, and a fresh latest 1-minute close. A seven-complete-UTC-day backfill is the initial coverage target; readiness remains the source of truth.

## Request and persistence rules

- Bitbank short-interval history is addressed by pair, interval, and UTC calendar date (YYYYMMDD).
- Process oldest dates first and cap requests per worker invocation.
- Persist completion per (pair, interval, UTC date) so a process restart resumes without replaying completed work.
- A failed date must remain retryable; only successful fetch + durable ingest may advance its checkpoint.
- Repeated ingestion is safe because market event IDs are conflict-protected.
- Keep request spacing conservative and do not run broad concurrent backfills.
- Backfill is opt-in until checkpoint storage, authentication, rate limits, observability, and tests are complete.

## Current implementation

backfill_planner.py provides deterministic UTC date expansion, normalized pair ordering, completed-job skipping, and a hard per-batch request cap. It does not issue exchange requests or write checkpoints. The worker, database checkpoint table, authenticated admin trigger, and dashboard progress view remain follow-up work and must pass CI before any production backfill begins.
