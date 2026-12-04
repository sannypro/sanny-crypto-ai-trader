# Phase 6.9.1 — Resumable historical candle backfill

## Purpose

Replace one long pair-wide historical backfill with independently checkpointed daily tasks. Each task is one pair, one completed calendar date and one candle timeframe. The checkpoint is stored in the existing \`paper_scheduler_jobs\` table; this phase does not add or alter database tables.

## Task planning

- Today's 1m/5m/15m candles are refreshed first as the live-day data step.
- Historical tasks cover the previous nine completed calendar days, excluding today.
- Timeframes are processed in 1m, 5m, 15m order. Dates and eligible pairs are interleaved so one pair cannot consume the entire cycle before the others receive data.
- Each task name is deterministic: \`candle-bf-{pair}-{YYYYMMDD}-{interval}\`.

## Checkpoint and retry behavior

- A task marked \`completed\` is skipped permanently on later cycles.
- A running task can be reclaimed after five minutes if its prior worker was abandoned.
- Empty, partial and failed tasks are retryable after fifteen minutes.
- Candle event IDs remain deduplicated, so a retry after a process interruption does not create duplicate market history.
- Each paper cycle attempts at most 18 newly claimed tasks. Remaining tasks continue on later scheduled cycles.

## Trading safety

The selector still independently requires at least 9,600 closed 1m, 1,800 closed 5m and 600 closed 15m candles, plus its existing continuity, freshness and walk-forward checks. A partially completed backfill never relaxes those requirements. Incomplete evidence remains NO TRADE.

The runner remains restricted to Supabase PostgreSQL, Gemini-first analysis, paper mode and \`LIVE_TRADING_ENABLED=false\`. This phase makes no exchange order calls and does not change the virtual paper balance.

## Fair retry order

Within each cycle, completed tasks are skipped. Tasks with no prior start are attempted before any previously attempted task. Once all pending tasks have been visited, retryable tasks are ordered by their oldest prior start timestamp; original task order provides a stable tie-breaker. This keeps the bounded task budget fair when one market/date repeatedly fails while preserving the existing retry interval and stale-running recovery.
