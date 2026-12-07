# Stage 1 — Supabase Egress Audit & Root Cause Analysis

**Repository:** `sannypro/sanny-crypto-ai-trader`  
**Supabase project:** `sanny-crypto-ai-trader` (`zseotgdiktzgidbuncjt`)  
**Audit date:** 2026-12-07  
**Scope:** Read-only inspection. No schema, data, secrets, scheduler, or application settings changed.

## Executive summary

The organization warning identifies **Egress Exceeded** in the previous billing cycle. The available project-level database statistics show a potentially expensive repeated historical candle-read query and a very high volume of market-event insert attempts. These are optimization leads, not a byte-accurate attribution of the prior billing-cycle egress.

The second project in the same organization had far fewer log records in the inspected 24-hour window, but logs are not a substitute for the billing Egress breakdown. The organization-level usage page must still be used to attribute actual egress between projects and services.

## Current project snapshot

- Project status at audit: `ACTIVE_HEALTHY`.
- Database engine: PostgreSQL 17.
- Database size: approximately **603 MB**.
- Public tables: **16**.
- `public.market_events`: approximately **589 MB**, with **864,438** rows reported by the table listing.
- Largest table by total relation size: `market_events` (617,734,144 bytes).
- `pg_stat_statements` statistics reset: `2026-12-03 18:17:56+00`.

## Query-statistics findings

Since the statistics reset:

1. Market event insert statement:
   - Calls: approximately **5,002,783**.
   - Rows inserted: approximately **866,283**.
   - Statement uses `ON CONFLICT (event_id) DO NOTHING`.
   - This indicates substantial repeated insert attempts relative to successful inserts. It is primarily write/query-load evidence, not direct proof of outbound egress.

2. Historical market-event SELECT statement:
   - Calls: **15,878**.
   - Rows reported by `pg_stat_statements`: **47,037,424**.
   - The query selected all market-event columns, including JSON `payload`, and used a window-function revision-ranking subquery before applying its final limit.
   - Average rows reported per call: approximately 2,961.
   - This is the strongest database-read optimization lead. The current repository implementation has a PostgreSQL-specific `DISTINCT ON` path in `_build_postgresql_candle_history_statement`, which is narrower than the historical window-function query observed in statistics. Re-check current production query statistics after the current code has run long enough to establish a fresh baseline.

3. Other frequent activity includes scheduler job reads/writes and worker lease operations. Those are comparatively small rows in the current result and should not be changed before measuring their contribution.

## 24-hour unified-log snapshot

Window: `2026-12-06T02:58:00Z` to `2026-12-07T02:58:00Z`.

Crypto Trader project log records:
- PostgreSQL: 4,755
- PostgREST: 3,241
- Supavisor: 2,105
- PgBouncer: 440
- Edge logs: 26
- Realtime: 18
- Storage: 16

The sampled Edge records were Supabase management-plane health/readiness and storage-bucket checks, not evidence of dashboard client traffic. These counts are log volume, not transferred bytes. The PostgREST sample did not expose application request paths, so it cannot be used to identify top client endpoints.

Second organization project log records in the same window:
- PgBouncer: 69
- PostgreSQL: 10

This comparison is indicative only. It does not establish which project consumed the previous cycle's Egress.

## Code-level observations

- `src/sanny_crypto/market_data/storage.py` contains bounded event reads and a PostgreSQL-specific `DISTINCT ON` candle history path.
- `src/sanny_crypto/api/market_data.py` exposes `GET /market-data/events` with a maximum limit of 1,000 and a status endpoint.
- `src/sanny_crypto/market_data/processor.py` writes individual stream events and batches candle inserts where supported.
- `src/sanny_crypto/backtest/service.py` loads up to 12,000 candles per timeframe (up to 36,000 rows per pair), paging in batches of 1,000. This is called by both `GET /selection/data-readiness/{pair}` and the market-wide walk-forward selection service. The readiness endpoint returns a compact summary after loading the full candle frames, making it a high-priority candidate for short-lived caching/request coalescing, provided freshness and history-completeness rules remain intact.
- `src/sanny_crypto/selection/service.py` evaluates multiple scanner-eligible pairs concurrently (up to two at a time) and loads the full historical frames for each candidate. Repeated dashboard requests to market-wide selection can therefore trigger large overlapping historical reads.
- The production paper scheduler uses short-interval position management and persisted scheduler/lease state. Preserve trading and risk behavior during optimization.
- The architecture documentation confirms GitHub Actions is the production backfill trigger; the legacy Supabase Cron implementation is superseded and remains a cleanup item pending production verification.

## Stage 1 conclusion

**Stage 1 audit is complete, with one important billing-attribution gap.**

The leading application-level optimization target is repeated, wide historical candle reads from `market_events`, followed by repeated insert attempts and unnecessary dashboard/API refreshes. However, the actual source of the previous billing-cycle egress is not yet proven.

Before claiming an Egress reduction or changing production behavior, obtain the Supabase Usage page's previous-cycle **Total Egress** breakdown (per project and service). The usage page's byte/GB values are the authoritative billing attribution.

## Stage 2 implementation priorities

1. Trace every caller of candle-history reads and identify the highest-frequency / widest-range call paths.
2. Verify the deployed query plan and confirm the current `DISTINCT ON` SQL is active in production.
3. Reduce repeated history reads using safe in-process TTL caching or request coalescing where freshness requirements permit.
4. Ensure API consumers request only the fields and bounded rows they need.
5. Measure before/after query calls and rows; preserve candle completeness, paper ledger, risk checks, and scheduler behavior.

## Safety

No production writes, schema changes, project pauses, billing changes, credential changes, or trading-rule changes were performed during this audit.


## Stage 2 — Application-level egress and query optimization progress

**Status at 2026-12-07 03:14 UTC:** changes committed to `main`, GitHub CI passed, and the latest Render deployment is live with successful `/api/v1/health` checks.

### Stage 2.1 — Short-lived historical candle frame cache

Updated `src/sanny_crypto/backtest/service.py`:

- Runtime `load_frames()` calls reuse an in-process cache for up to **8 seconds**.
- Cache identity includes normalized pair, total limit, per-timeframe limits, and history-window multiplier.
- Cache entries are separated by UTC-independent minute bucket; the bucket is recomputed only after acquiring the per-request lock, so a waiter cannot reuse a pre-boundary entry after a candle minute changes.
- Identical concurrent reads for the same request identity are coalesced behind one per-key lock.
- Cache size is bounded to 32 entries; lock bookkeeping is pruned.
- Explicit `now_ms` calls and progress-logging calls bypass the cache.
- Returned `AnalysisCandle` models are deep-copied, preventing caller mutation from contaminating cached values.

Regression coverage includes cache reuse, concurrent request coalescing, minute-boundary expiry, explicit-clock bypass, and caller-mutation isolation.

### Stage 2.2 — Narrow shadow-trade dashboard projection

Updated `SQLAlchemyPaperLedgerRepository.list_recent_shadow_trades()` to select only the nine fields required by the authenticated dashboard and its storage test: `shadow_id`, `audit_id`, `generated_at_ms`, `pair`, `strategy`, `blocked_stage`, `rejection_reasons_json`, `entry_price_jpy`, and `horizon_results_json`.

This avoids fetching unused fee, slippage, spread, notional, entry-source, resolution-flag, and create/update timestamp columns for every dashboard row. Shadow analytics, markout updates, paper fills, and the ledger are unchanged.

### Stage 2.3 — Visibility-aware dashboard polling

Updated `src/sanny_crypto/static/paper_dashboard.html`:

- The 30-second dashboard polling timer is stopped while the browser tab is hidden.
- When the tab becomes visible again, the dashboard refreshes immediately and resumes its 30-second timer.
- Login, recovery, logout, manual refresh, and the existing dashboard data endpoints remain unchanged.

### Production query-plan check

The existing partial index `ix_market_events_pair_interval_closed_ts_v2` is **123 MB** and is already used by the PostgreSQL candle-history query plan. A representative bounded `btc_jpy / 1min` history query with a 9,600-minute range planned an Index Scan using this index. No additional index was created; adding another large index without evidence of a missing access path would increase storage and write overhead.

### Measurement caveat and next verification

The observed `pg_stat_statements` counters span multiple deployments since their last reset on 2026-12-03. They cannot isolate the effect of the new cache. The previous window-function query's 15,878 calls / 47,037,424 rows are historical cumulative counters, not a post-deployment measurement. Capture a new counter snapshot and compare deltas over a defined observation window before claiming a percentage reduction.

The Supabase organization Usage page's previous-cycle Total Egress breakdown is still required to attribute the original billing warning to a project/service. Application optimizations do not by themselves prove that the historical billing overage has been resolved.

### Latest deployment safety

The latest cache-boundary hardening commit passed GitHub CI (Ruff and Pytest). Render deployed it successfully; the new instance completed startup and returned `200 OK` from `/api/v1/health`. Paper mode remains enabled and live trading remains disabled.


### Stage 2.4 — PostgreSQL-side backfill readiness summaries

**Production status at 2026-12-07 03:25 UTC:** deployed and exercised by the scheduled backfill cycle.

The historical backfill readiness scan previously called `BacktestService.load_frames()` for each candidate and transferred up to 9,600 1m + 1,920 5m + 640 15m candle models per pair into the application just to calculate readiness.

The PostgreSQL repository now exposes `get_candle_readiness_summary()`. It selects the latest closed candle revisions, validates the OHLCV payload, deduplicates candle timestamps, and computes counts, first/last timestamps, large-gap counts, and timeframe overlap inside PostgreSQL. The worker consumes the compact three-interval summary and falls back to the existing full-frame implementation for repositories without PostgreSQL support.

The summary query is bounded by a transaction-local `statement_timeout` (`CANDLE_COVERAGE_QUERY_TIMEOUT_MS`). The implementation does not change candle records, trading decisions, paper fills, or live-trading state.

Regression coverage compares compact-summary readiness with the existing full-frame readiness for complete history and tests missing history, gaps, invalid OHLC, stale data, the worker's no-full-frame fast path, and SQLite fallback.

**Live evidence:** the latest Render deployment (`dceb3798b5e6daa8c18c1f49b2414c302f65badf`) is `live`. The scheduled backfill cycle started normally, completed a four-pair readiness batch, and logged `Backfill readiness summary loaded` for all four checked pairs. Render health checks returned `200 OK`; no application warning/error logs were observed in the inspected deployment window. GitHub CI and dashboard CSS build both passed for the deployed commit.

### Updated performance-measurement caveat

A fresh `pg_stat_statements` inspection still shows the older full-frame window-function query at 15,878 calls / 47,037,424 rows and 669.82 ms mean execution time. These counters accumulated since the last statistics reset and include earlier deployments; they are **not** a post-Stage-2.4 baseline and must not be presented as current-cycle traffic. The new production worker logs prove the compact-summary code path is executing, but a clean before/after egress delta still requires a controlled observation window and a fresh counter snapshot.



## Stage 2 continuation — verified repository and database evidence (2026-12-07 04:12 UTC)

This section supersedes the earlier Stage 2 progress snapshot above where newer commits provide additional evidence. It does not claim that the post-Stage-2.4 code has reached production.

### Additional Stage 2 implementation on main

The following changes are present on `main`:

- `5876b05` — readiness-only selection checks use the compact PostgreSQL summary and skip full candle-frame reads for pairs that are not ready. Full frames are still loaded for candidates that pass readiness and require actual strategy research.
- `db89151` — the closed-candle predicate now matches the existing partial-index predicate.
- `e47ce92` — market-wide readiness uses compact database summaries instead of transferring candle frames solely to calculate readiness.
- `fac7156` — logs bounded readiness-summary query duration, interval count, row count, and safe failure timing.
- `9f5becf` — regression coverage for the compact market-wide readiness path.

GitHub Actions for commit `9f5becf`: CI run **#1036** (Ruff + Pytest) succeeded; dashboard Tailwind build **#62** succeeded. The repository's latest documentation-only commits do not change runtime code.

### Read-only production database verification

The crypto project `zseotgdiktzgidbuncjt` is `ACTIVE_HEALTHY` (PostgreSQL 17, Tokyo region). The separate project `arhhzxncyyayputtgucm` was listed for organization context only and was not queried or modified.

At this snapshot:
- `market_events` total relation size: **611 MB**; estimated live rows: **894,235**.
- `pg_stat_statements` remains cumulative since its recorded reset on 2026-12-03; it was not reset.
- The historical wide candle SELECT still shows **15,878 calls / 47,037,424 rows** in cumulative statistics. These are not post-change deltas.
- Other full candle-history query shapes remain in the cumulative view (including 1,955 calls / 2,121,160 rows and 199 calls / 329,726 rows). Their presence does not prove that the new readiness-only path is still issuing those reads; they may include earlier deployments and actual research reads.
- A read-only `EXPLAIN` of the current closed 1m readiness lookup selected `ix_market_events_pair_interval_closed_ts_v2` via an Index Scan. This was a planner check, not `EXPLAIN ANALYZE`; no production workload benchmark is claimed.
- The prior-cycle Supabase organization Usage page breakdown was not available through the connected database tools. Exact billing egress attribution therefore remains unresolved.

### Stage 2 status and next verification

**Stage 2 remains in progress.** The code-level optimizations and regression tests are in `main`, but the post-Stage-2.4 Render deployment has not been independently verified in this continuation. The latest CI success is not a deployment confirmation.

Next:
1. Verify the Render deployment containing commits `5876b05` through `fac7156` is Live and healthy.
2. Observe a defined production window and collect the new `Candle readiness summary SQL completed` timings plus `/api/v1/market-data/status` cache metrics.
3. Compare query-stat deltas over that window without resetting shared `pg_stat_statements` counters; separate readiness-summary queries from full frames legitimately required for strategy research.
4. Keep the 9,600 / 1,920 / 640 closed-candle thresholds, freshness/continuity checks, strategy/risk logic, paper ledger, and live-trading-disabled setting unchanged.
5. Do not begin Stage 3 until Stage 2's bounded-query and reduced-unnecessary-read exit criteria are verified.

No schema, data, credentials, scheduler settings, trading settings, or production rows were changed during this continuation.



## Stage 2 production verification — Render and live database snapshot (2026-12-07 04:26 UTC)

### Deployment verified

Render workspace `My Workspace` was explicitly confirmed by the user for inspection. The correct service `sanny-crypto-ai-trader` is configured from this repository's `main` branch with automatic deploys on commit. Its latest deployment is **Live**:

- Render service: `srv-dc992o7lk1mc73e6o2og`
- Deployment: `dep-dcb35he8bjmc739u0eog`
- Commit: `ed79e42c4293cdbdcf42b2085fd391b0e0e674ac`
- Deploy finished: `2026-12-07T04:16:31Z`
- Health-check requests in the observed logs returned HTTP 200.
- Runtime readiness logs show the historical backfill readiness scanner loading compact summaries for individual pairs (three intervals per pair). This confirms the compact-summary path is active in the deployed runtime.
- No error-level logs were found in the inspected 10-minute window. One shutdown interruption warning at the deployment boundary was observed and is consistent with the previous instance being replaced; it is not evidence of an active stuck cycle.

### Production query statistics (read-only)

A fresh read-only inspection of `pg_stat_statements` identified the compact readiness SQL by its `interval_config` / `CROSS JOIN LATERAL` shape:

- Query ID `-7518966939622282953`: 48 calls, 144 result rows, 2,714.27 ms mean, 3,531.10 ms max.
- Query ID `-2141068801297036676`: 20 calls, 60 result rows, 2,452.59 ms mean, 2,849.42 ms max.
- A further related shape had one call, three rows, and 2,866.29 ms.
- These are cumulative counters, not a clean isolated observation-window delta. Do not describe them as a measured before/after improvement.
- The query returns only three interval summary rows per pair, but its multi-second execution time is a material optimization target. Investigate the full plan and index access patterns before making changes. Do not run `EXPLAIN ANALYZE` against the live production workload without a bounded load/safety review.
- The existing partial index was previously confirmed in the planner-only `EXPLAIN` for a closed 1m candle lookup.

### Deployment/region and runtime observations

- Render service region is **Virginia**; the active Supabase database region is **Tokyo (ap-northeast-1)**. This cross-region placement is a plausible source of added round-trip latency and should be evaluated with actual connection/query timings before any region migration. Do not change regions or migrate resources in this stage.
- The Render metrics endpoint returned sparse samples for the one-hour window; HTTP request count and latency series were empty, so no reliable p95 or request-volume claim is possible from this sample.
- The observed candle refresh loop took about 82 seconds for a configured 60-second cadence and logged `next_delay_seconds=0.0`. This is a separate ingestion cadence finding, not proof of a Stage 2 query regression; carry it to the relevant ingestion/scheduler stage and do not change its behavior here.
- Backfill readiness scanning continued to process compact summaries and completed historical tasks were visible in logs. A few task results reported all received candles as duplicates; this is normal deduplication evidence, not a failed persistence claim.

### Updated Stage 2 decision

**Stage 2 remains in progress; do not start Stage 3 yet.** Render deployment is now verified, and the compact readiness path is active. However, the query mean around 2.5–2.7 seconds, missing clean observation-window deltas, unavailable HTTP/cache endpoint metrics, and unresolved billing-period egress attribution prevent the Stage 2 exit criteria from being fully evidenced.

Next safe actions:
1. Trace the two compact readiness query variants to their exact callers and parameters; distinguish market-wide readiness scans from per-pair backfill readiness and real strategy-frame loads.
2. Capture a time-bounded query-stat snapshot, wait through a representative production interval, then capture a second snapshot. Calculate deltas without resetting global statistics.
3. Retrieve the application's status endpoint/cache metrics through a supported authenticated/read-only route, or instrument a compact safe status log if no route is accessible. Do not expose secrets.
4. Evaluate the Virginia-to-Tokyo database round-trip cost before proposing any region move.
5. Optimize only the identified slow readiness SQL if its plan and tests justify it; preserve the 9,600 / 1,920 / 640 readiness thresholds, freshness/continuity checks, authorization, idempotency, ledger, and risk behavior.

No production configuration, database schema, rows, credentials, scheduler settings, or trading settings were changed during this verification.
