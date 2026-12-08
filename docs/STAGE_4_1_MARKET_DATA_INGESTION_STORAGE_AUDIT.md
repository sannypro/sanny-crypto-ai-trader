# Stage 4.1 — Market-data ingestion and storage audit

**Audit date:** 2026-12-08 (UTC)  
**Repository:** `sannypro/sanny-crypto-ai-trader`  
**Scope:** source-level ingestion, deduplication, backfill/checkpoint, and historical-reader trace; read-only production metadata snapshot.  
**Status:** source/read-boundary audit and 43-pair checkpoint readiness census complete; exchange-catalog reconciliation, provenance policy, and partial-checkpoint behavior are Stage 4.2 follow-ups.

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
- Selection/walk-forward services use that backtest history service and existing readiness checks. The backtest API delegates to `BacktestService`; selection and paper auto-entry also reuse the same frame loader. The historical backfill worker calls the database-side `get_candle_readiness_summary` first and falls back to `load_frames` only when that optimized summary adapter is unavailable.
- `GET /market-data/events` is a separate bounded event reader (maximum 1,000 recent rows) through `MarketDataProcessor.list_events()` and `market_events`; it is not the full historical candle API. `GET /market/candlesticks/{pair}` fetches from Bitbank and ingests the response rather than reading a cold archive. The authenticated/admin historical backfill route also fetches from Bitbank and writes through the processor; it is not a read path for archived history.
- The concrete SQLAlchemy market-event repository implements `list_candle_events()` and `list_events()`. `BacktestService` also supports an optional `list_candle_events_page()` adapter interface, but that method is not implemented by the inspected concrete repository; the current SQLAlchemy path uses bounded timestamp-window reads through `list_candle_events()`.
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

1. Reconcile the 43 checkpoint pairs against the live Bitbank catalogue and explain any active pairs without checkpoint history or checkpoint pairs no longer listed. The 43-pair readiness census is complete for the checkpoint universe only.
2. Preserve the mapped read boundaries in any future archive design: `BacktestService` candle-history reads, database-side readiness summaries, and the bounded `/market-data/events` reader must each have an explicit compatibility/retention decision. The optional page-reader protocol is not implemented by the current concrete SQLAlchemy repository.
3. Clarify whether source-independent event IDs are intentional and how provenance should be preserved when identical payloads arrive through multiple ingestion paths.
4. Decide and test the expected handling of completed checkpoints with partial nonzero persisted coverage; preserve exchange listing history and maintenance gaps.
5. Record retention requirements for market events versus paper ledger, risk, decision/audit evidence, and scheduler state. Do not delete or rewrite source rows.

## Stage 4.1 conclusion

The audit confirms a single append-oriented Supabase event store with deterministic content-based event IDs, bounded closed-candle history reads, and persistent per-day/timeframe backfill task status. The main archive prerequisite is not yet satisfied: the complete historical reader inventory and a verified per-pair continuity matrix are still outstanding. No archive provider should be selected or provisioned until those gaps are closed and Stage 4.3 cost/retrieval tradeoffs are evaluated.

**No egress reduction is claimed.** The production observations above describe database storage and scheduler metadata only; they do not measure Supabase cached or uncached egress.


## Production candle-readiness census for checkpoint pairs (2026-12-08 10:36–10:37 UTC)

A read-only SQL census reproduced the application's current `get_candle_readiness_summary` selection and validation rules for all 43 distinct pairs represented in persisted `candle-bf-*` checkpoint keys. These 43 are the historical checkpoint universe; this does not independently prove that every pair is still listed or trade-enabled. To keep database work bounded, the 43 pairs were queried in eleven batches of three or four. Each batch obtained its own `now_ms` from PostgreSQL `clock_timestamp()`, avoiding a stale client-supplied clock.

The query used the configured requirements from `SelectionDataReadiness`: 9,600 1m, 1,920 5m, and 640 15m closed candles per pair; a two-times lookback window; newest revision per timestamp; payload/model validation; and the application's large-gap threshold (>3 timeframe intervals).

| Metric | Result |
|---|---:|
| Checkpoint pairs assessed | 43 |
| Pair/timeframe combinations | 129 |
| Pairs meeting all three candle-count requirements | 43 / 43 |
| 1m counts | 9,600 for every pair |
| 5m counts | 1,920 for every pair |
| 15m counts | 640 for every pair |
| Invalid OHLC values | 0 |
| Large gaps under the application threshold | 0 |
| Non-monotonic timestamps | 0 |
| Minimum common timeframe overlap | 9,593 minutes |
| Maximum common timeframe overlap | 9,595 minutes |
| Latest 1m close age across batches | 27–111 seconds |
| Future latest-close timestamps | 0 |
| Computed readiness status | 43 ready |

The computed status reproduces the predicates in `SelectionDataReadiness.evaluate_summary`: minimum counts, no invalid/unclosed or non-monotonic records, no large gaps, common overlap of at least 9,585 minutes, and no future or stale latest 1m close. All 43 pairs passed these checks in the recorded observation window.

**Scope limitation:** this verifies the bounded 9,600/1,920/640-candle readiness windows used by the application, not lifetime historical completeness, all exchange-listed pairs, or every historical date. It is a snapshot across eleven short query windows, not one transactionally consistent point-in-time database snapshot. The 43 checkpoint pairs are not asserted to be the entire current exchange catalogue.

No source data was bulk-exported, modified, or backfilled. The query returned aggregate counts and timestamp boundaries only. It does not measure egress.
