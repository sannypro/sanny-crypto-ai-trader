# Phase 6.18 — Pair-priority multi-timeframe backfill

## Problem

The previous task plan processed every eligible pair's 1-minute history before moving to 5-minute and then 15-minute history. The selector requires all three timeframes, so a pair could remain unusable until many cycles later even after substantial 1-minute backfill had completed.

## Change

The resumable planner now follows the scanner's ranked pair order. For each pair, it interleaves the completed dates with the 1m, 5m and 15m timeframes. This lets the highest-ranked pair reach complete multi-timeframe history progressively rather than filling one timeframe across the whole universe first.

The existing 18-task budget per run is unchanged. Each task remains one pair, one completed date and one timeframe. Completed tasks remain permanently skipped; empty, partial and failed tasks retain the existing retry behavior. Never-attempted tasks are still prioritized ahead of retries, so a repeatedly failing high-ranked pair cannot starve new work for later pairs. Scheduler checkpoints for the entire task plan are fetched in one database query rather than one round-trip per candidate task. This reduces pre-backfill latency for a full research universe without changing claim, retry or completion semantics.

## Readiness and safety

- Today's closed-candle refresh still runs before historical backfill.
- Backfill covers the previous nine completed calendar days.
- The walk-forward selector still requires at least 9,600 closed 1m, 1,920 closed 5m and 640 closed 15m candles, plus continuity, freshness, OHLC and overlap validation. These counts provide 9,600 minutes of data across each timeframe.
- No readiness threshold is reduced. A pair with an incomplete timeframe, stale candles or any other selector failure remains NO TRADE.
- The persisted one-hour entry cadence, Gemini-first context, independent Python validation, microstructure checks, portfolio-risk controls and paper ledger are unchanged.
- No forced paper order, live order, leverage or exchange private API is introduced. Keep `TRADING_MODE=paper` and `LIVE_TRADING_ENABLED=false`.

## Verification

A regression test checks that scanner-ranked pairs receive a sequence interleaving dates and all three timeframes. Existing tests continue to verify that completed tasks are skipped, retryable failures recover and never-attempted work is not starved. CI must pass before release.

This change improves how quickly complete research evidence is gathered for early-ranked markets; it does not guarantee that any strategy will qualify or become profitable.


## Phase 6.20 verification hardening

A later production verification found that a task could be marked `completed` after a duplicate-only ingest even when the requested pair/timeframe/day had no corresponding persisted candles. The resumable worker now:

- Validates every returned candle belongs to the exact pair, timeframe and requested UTC calendar day.
- Rejects duplicate timestamps within one API response.
- Checks the event store for the persisted unique candle timestamps before marking a task complete.
- Reopens legacy `completed` checkpoints when the requested UTC day has no persisted candle coverage.
- Uses UTC, matching Bitbank's candle-date endpoint, for current-day refresh and historical task planning.
- Keeps the existing 18-task execution budget, retry interval, nine-day lookback, scanner ordering and all selector readiness thresholds.

A completed checkpoint is still not equivalent to pair readiness: the walk-forward gate independently enforces 9,600 closed 1m, 1,920 closed 5m and 640 closed 15m candles, data continuity, OHLC validity, freshness and timeframe overlap.
