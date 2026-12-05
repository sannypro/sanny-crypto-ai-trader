# Phase 6.9.1 — Resumable historical candle backfill

## Purpose

Replace one long pair-wide historical backfill with independently checkpointed daily tasks. Each task is one pair, one completed calendar date and one candle timeframe. The checkpoint is stored in the existing \`paper_scheduler_jobs\` table; this phase does not add or alter database tables.

## Task planning

- Today's 1m/5m/15m candles are refreshed first as the live-day data step.
- Historical tasks cover the previous nine completed calendar days, excluding today.
- Tasks follow scanner-ranked pair order; within each pair, each completed date is interleaved across 1m, 5m and 15m. This gives higher-ranked pairs complete multi-timeframe evidence progressively. Never-attempted tasks are still prioritized before retries, so one repeatedly failing pair cannot starve later pairs.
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


## Phase 6.18 — Pair-first multi-timeframe readiness

The task order was refined so each scanner-ranked pair progresses across all required timeframes together instead of completing the entire universe's 1m history first. The 18-task budget, retry policy and full selector readiness thresholds are unchanged. See [Phase 6.18 — Pair-priority multi-timeframe backfill](PHASE_6_18_PAIR_PRIORITY_BACKFILL.md).
