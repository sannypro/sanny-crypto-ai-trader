# Stage 4.1 — Market-data ingestion and storage audit

**Audit date:** 2026-12-08 (UTC)  
**Repository:** `sannypro/sanny-crypto-ai-trader`  
**Scope:** source-level ingestion, deduplication, backfill/checkpoint, and historical-reader trace; read-only production metadata snapshot.  
**Status:** preliminary audit recorded; a bounded 16-pair readiness sample is captured below; full-universe coverage/continuity and complete reader inventory remain open.

## Safety and scope

This audit made no production writes, backfills, schema/index changes, deletes, archive exports, or configuration changes. No Supabase development branch was created. No R2 bucket or other archive resource was provisioned. Paper-only mode remains required: `TRADING_MODE=paper`, `LIVE_TRADING_ENABLED=false`.

## Source-level findings

### Ingestion and identity

- The canonical market-event table is `public.market_events`, represented by `SQLAlchemyMarketEventRepository` in `src/sanny_crypto/market_data/storage.py`.
- The row envelope stores `event_id`, exchange, pair, event type, source, event timestamp, receive timestamp, optional sequence ID, and JSON payload. There is no archive tier, archive manifest, partition key, or cold-storage locator in this row contract.
- `candle_event()` uses the candle interval and timestamp as its explicit identity component. `_event()` computes a SHA-256 event ID from canonical JSON containing exchange, pair, event type, timestamp, identity, and payload. The `source` field is not part of that hash input. Since inserts are conflict-safe on `event_id`, identical normalized candle content from separate source labels can resolve to the same row; the first persisted row's source label may therefore be retained. This is an audit question to confirm as intended provenance semantics, not a claim that current rows are corrupt.
- Historical candle reads select the newest revision per timestamp, filter to historical or closed candles, and accept bounded pair/timeframe/time-range parameters. This preserves latest-revision semantics and avoids treating open stream snapshots as closed history.

### Backfill and checkpoints

- Daily tasks are deterministically keyed by pair, UTC date, and timeframe (`candle-bf-<pair>-<YYYYMMDD>-<interval>`) and persisted through `paper_scheduler_jobs`; no separate backfill-checkpoint table was found in the inspected schema.
- The runner claims each task with retry/stale timeouts, validates every returned candle against the requested pair, timeframe, UTC-day range, and duplicate-timestamp constraint, ingests the batch, then verifies the exact returned timestamps are persisted before marking a new task complete.
- Previously completed tasks are rechecked using persisted daily candle counts. The current skip condition is positive coverage (`persisted_count > 0`), not a complete expected-timestamp-set comparison. Existing tests cover a completed task with zero persisted rows being retried, and exact timestamp checks for newly fetched tasks; a completed task with *partial but nonzero* persisted coverage is not explicitly tested in the inspected test file. Stage 4.2 should define the expected behavior and add a regression test before changing checkpoint semantics. Expected bar counts must account for actual listing/availability and exchange maintenance rather than assuming every UTC day always contains a full nominal set.
- The worker is bounded and rotating: it scans a limited readiness candidate batch and processes a capped number of tasks per cycle. This is protective for the shared database pool, but a completed task count alone does not establish full-universe candle continuity.

### Historical readers and archive boundary

- The primary frame-loading path is `BacktestService` in `src/sanny_crypto/backtest/service.py`, which reads pair/timeframe candle history through the market-event repository and applies closed-candle validation before constructing research frames.
- Selection/walk-forward services use that backtest history service and existing readiness checks. The inspected API surfaces include backtest and selection endpoints; paper auto-entry also reuses the backtest frame loader.
- The repository tree and inspected source contain no Parquet writer/reader, R2/S3 object-storage client, archive manifest, archive restore routine, or unified hot/archive history abstraction. Current historical reads are therefore Supabase-hot-store reads; no cold-history fallback was identified.
- The existing 8-second in-process frame cache is transient runtime reuse, not durable archive storage.

## Production metadata snapshot (read-only)

Supabase project `zseotgdiktzgidbuncjt`, queried 2026-12-08:

| Item | Observed value | Interpretation |
|---|---:|---|
| `market_events` total relation size | 759 MB | Heap + indexes/other relation storage |
| `market_events` heap size | 348 MB | Table heap only |
| Estimated live rows | 1,102,919 | PostgreSQL statistics estimate, not exact COUNT |
| Estimated dead rows | 1,785 | PostgreSQL statistics estimate |
| Last auto-analyze | 2026-12-07 20:40:54 UTC | Statistics maintenance timestamp |
| `paper_scheduler_jobs` total size | 400 kB | Small operational checkpoint/status table |
| Estimated `paper_scheduler_jobs` rows | 1,492 | PostgreSQL statistics estimate |

The scheduler table contained 1,488 `candle-bf-*` jobs in `completed` state with no non-empty error field in the queried snapshot. This is checkpoint metadata, not proof that all required candles remain present or that every pair/timeframe is continuous.

Largest observed `market_events` indexes:

| Index | Size | `idx_scan` snapshot |
|---|---:|---:|
| `ix_market_events_pair_interval_closed_ts_v2` | 158 MB | 21,539 |
| `market_events_pkey` | 131 MB | 141,375,852 |
| `ix_market_events_pair_type_timestamp_received` | 80 MB | 35,646 |
| `ix_market_events_pair_type_received` | 28 MB | 16,201 |
| `ix_market_events_exchange_timestamp` | 13 MB | 75 |

Index counters are cumulative PostgreSQL statistics; their reset time was not established, so they must not be interpreted as a controlled usage window or as proof an index can be removed. Database/table size is not egress.

## Stage 4.1 gaps still to close

1. Build a per-pair 1m/5m/15m coverage and continuity matrix using the application's existing readiness semantics, including latest closed-bar freshness and gap checks. Use bounded read-only observations; do not run an unbounded full-table diagnostic scan.
2. Trace every production call site and repository adapter for historical candle reads, including any alternate pagination adapter, before designing an archive boundary.
3. Clarify whether source-independent event IDs are intentional and how provenance should be preserved when identical payloads arrive through multiple ingestion paths.
4. Decide and test the expected handling of completed checkpoints with partial nonzero persisted coverage; preserve exchange listing history and maintenance gaps.
5. Record retention requirements for market events versus paper ledger, risk, decision/audit evidence, and scheduler state. Do not delete or rewrite source rows.

## Stage 4.1 conclusion

The audit confirms a single append-oriented Supabase event store with deterministic content-based event IDs, bounded closed-candle history reads, and persistent per-day/timeframe backfill task status. The main archive prerequisite is not yet satisfied: the complete historical reader inventory and a verified per-pair continuity matrix are still outstanding. No archive provider should be selected or provisioned until those gaps are closed and Stage 4.3 cost/retrieval tradeoffs are evaluated.

**No egress reduction is claimed.** The production observations above describe database storage and scheduler metadata only; they do not measure Supabase cached or uncached egress.


## Bounded production candle-readiness sample — all checkpoint pairs (2026-12-08 10:28 UTC)

A read-only SQL sample reproduced the application's `get_candle_readiness_summary` selection rules for all 43 distinct pairs represented in persisted `candle-bf-*` checkpoint keys. The 43 names are the historical checkpoint universe, not a guarantee that all 43 pairs remain currently listed or trade-enabled. The sample used the configured requirements from `SelectionDataReadiness`: 9,600 1m, 1,920 5m, and 640 15m closed candles per pair, the two-times lookback window, newest revision per timestamp, payload/model validation, and the large-gap threshold (>3 timeframe intervals). It was run in bounded batches of three or four pairs.

| 1m count per pair | Number of pairs | 5m/15m counts |
|---:|---:|---|
| 9,600 | 12 | All 1,920 / 640 |
| 9,599 | 8 | All 1,920 / 640 |
| 9,598 | 12 | All 1,920 / 640 |
| 9,597 | 11 | All 1,920 / 640 |

All 129 pair/timeframe combinations had zero invalid OHLC values, zero non-monotonic timestamps, and zero *large* gaps under the application's >3-interval gap rule. Twelve pairs passed all three count thresholds; 31 failed the 1m minimum by one to three candles. For the 12 count-passing pairs, common timeframe overlap exceeded the configured 9,585-minute minimum.

### Latest-candle timestamp exceptions

The query-time reference was 2026-12-08 10:28:15 UTC.

- 41 pairs had their latest 1m candle timestamp at 10:27 UTC, so its close time was 10:28 UTC (15 seconds old at query time).
- `btc_jpy` had a latest 1m timestamp of 10:28 UTC, whose calculated close time was 10:29 UTC — 45 seconds in the future.
- `eth_jpy` had a latest 1m timestamp of 10:29 UTC, whose calculated close time was 10:30 UTC — 105 seconds in the future.

The production `SelectionDataReadiness.evaluate_summary` logic treats future close timestamps as blockers. Therefore, of the 12 pairs that passed the count and common-overlap gates, `btc_jpy` was not ready at this snapshot due to its future 1m close timestamp; 11 were eligible on the sampled summary fields. `eth_jpy` was both below the 1m count threshold and had a future 1m close timestamp. The remaining 30 below-count pairs had no future-close exception in the observed latest timestamps.

**Important interpretation:** `gap_count = 0` is not proof that every adjacent expected bar exists. The production readiness SQL intentionally counts only gaps larger than three intervals; the minimum-count gate separately catches the 31 one-minute count shortfalls. Stage 4.2 should distinguish isolated missing bars from true large gaps, and should investigate why the BTC/ETH payloads produced future latest-close timestamps before changing any freshness rules. Do not backfill old days to address a future/latest-candle blocker; the code explicitly treats that as a recent-candle refresh concern.

No source data was read out as a bulk export, modified, or backfilled. The query returned aggregate counts/timestamps only. It does not measure egress.
