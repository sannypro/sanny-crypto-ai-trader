# Supabase Egress Optimization & Database Reliability Roadmap

**Project:** Sanny Crypto AI Trader  
**Plan version:** 1.0  
**Created:** 2026-12-07  
**Target deadline:** 2027-01-06  
**Status:** Stage 1 audit complete (previous-cycle billing attribution remains an evidence gap); Stage 2 database query optimization complete through Stage 2.39. Stage 3 dashboard/API optimization is in progress. See the dated implementation evidence in `docs/EGRESS_OPTIMIZATION_STAGE_1_AUDIT.md` and verify production state before advancing.

## Mission

Reduce Supabase uncached and cached egress, prevent Free Plan restrictions, improve database reliability, and preserve the existing application with minimal code changes. Keep the current Render/Python trading engine, Bitbank market-data integration, GitHub Actions paper runner, Gemini/provider fallback, dashboard, risk controls, and paper ledger working.

This is an optimization and reliability plan, not authorization to change trading strategy or enable live trading.

## Target architecture

- **Render:** primary Python execution environment for scheduler/worker processes, market collection, scanning, AI analysis, signal evaluation, risk checks, paper execution, and archive retrieval.
- **Supabase:** minimal operational database: scheduler state/jobs and leases, active cycles, open positions and position controls, paper orders/fills/cash ledger, risk state, essential bounded decision/audit summaries, and only the recent market data required by active readiness and execution paths.
- **Cloudflare R2 Standard:** optional external historical archive for verified old candles and research/backtest datasets. Use a private bucket, S3-compatible API, Parquet with Zstandard compression, manifests, checksums, bounded batch operations, and retryable uploads/downloads.
- **Exchange public API/stream:** source of fresh market prices and recent candles; do not assume an exchange can reproduce all old trades, tickers, or candles.
- **Dashboard:** read compact summaries and paginated details; never fetch entire historical datasets for ordinary page refreshes.

Render remains the execution engine. Supabase does not need a new heavy trading worker. R2 is introduced only after Stage 1 proves it is useful and Stage 4 validates the migration/retrieval design.

## Baseline facts and caveats

The read-only Supabase inspection performed on 2026-12-07 found approximately 619 MB database size, with approximately 605 MB in `public.market_events`. Historical candle events form most of that table. These are point-in-time measurements, not guaranteed current values.

The earlier egress optimization work documented in the repository includes:
- 8-second in-process historical candle frame cache and concurrent request coalescing;
- narrower shadow-trade dashboard projections;
- stopping 30-second polling while the dashboard tab is hidden, then refreshing on visibility;
- PostgreSQL-side candle-readiness summaries.

Do not reimplement these blindly. Verify their current code, deployment, and effectiveness first.

**Important:** database size is not egress. Storage reduction alone does not prove egress reduction. Egress attribution requires Supabase Usage breakdown for the relevant billing period and organization-level project accounting. A prior-cycle screenshot/breakdown is required to establish the source. Do not invent a percentage reduction before the baseline exists.

## Seven implementation stages

### Stage 1 — Egress audit and root-cause analysis
**Priority:** highest. **Target window:** 2026-12-07 to 2026-12-09.

- Inspect the previous billing cycle and current usage for uncached egress, cached egress, database/API, Storage, Realtime, and Edge Functions where shown.
- Inventory all Supabase projects in the organization and determine which projects the application actually uses. Do not assume two projects are active until configuration confirms it.
- Map high-volume endpoints, queries, dashboard refreshes, Render workers, GitHub Actions jobs, and any legacy scheduled jobs.
- Identify top response sizes, repeated reads, polling frequency, and full-history exports.
- Record baseline database size, table/index sizes, egress usage, request counts where available, and current production health.
- Preserve a copy of current configuration and document rollback steps.

**Exit criteria:** evidence-backed root-cause report and measurable baseline. If Usage breakdown is unavailable, record that limitation and continue code-level audit without claiming exact attribution.

### Stage 2 — Database query optimization
**Target window:** 2026-12-09 to 2026-12-12.

- Replace broad `SELECT *` with explicit required columns.
- Bound every list query; add pagination/cursors for history.
- Remove duplicate reads and N+1 query patterns.
- Batch writes where correctness permits; reuse database connections safely.
- Inspect query plans and existing indexes before adding or removing indexes.
- Keep response payloads small and preserve authorization/RLS behavior.
- Do not alter ledger transactions, idempotency, scheduler lease semantics, or risk calculations.

**Exit criteria:** tests prove identical required behavior with bounded query responses and fewer unnecessary reads.

### Stage 3 — Dashboard API and frontend optimization
**Target window:** 2026-12-12 to 2026-12-16.

- Deduplicate repeated API calls and reuse existing caches.
- Keep the existing 8-second historical cache behavior where valid; verify invalidation and stale-data handling.
- Pause unnecessary polling when dashboard is hidden; refresh appropriately when visible.
- Paginate historical activity and decision records.
- Fetch compact summaries for normal dashboard refreshes; load details only on demand.
- Refresh changed data only where a reliable version/timestamp mechanism exists.
- Preserve every existing dashboard feature and authentication boundary.

**Exit criteria:** dashboard remains fully functional and responsive while request count and transferred payloads fall.

### Stage 4 — Market data, backfill, and historical archive
**Target window:** 2026-12-16 to 2026-12-22.

- Audit Bitbank market-data ingestion, event IDs, deduplication, and backfill checkpoints.
- Ensure backfill is incremental and skips verified existing candles.
- Keep batch writes, bounded request spacing, retry fairness, and resumable checkpoints.
- Preserve required closed 1m/5m/15m candle coverage, timestamp continuity, freshness, and the current selector readiness requirements.
- Evaluate R2 only after identifying which historical data is safe to archive and which readers need it.
- If R2 is adopted: create a private Standard bucket; store compressed Parquet files with deterministic partitioning; write manifests with pair/timeframe/date ranges, row counts, schema version, and checksums; make upload idempotent; verify counts/checksums and perform a restore/read test.
- Implement a single historical-data access boundary so backtesting/research can retrieve hot Supabase data and archived R2 data without changing strategy logic.
- Use the exchange API only as a source for data it actually makes available. Do not assume old ticker/trade events can be reconstructed from an exchange API.

**Exit criteria:** 100% of required historical coverage is available through the application’s supported read path; archive parity and restore tests pass. Do not delete source rows during this stage.

### Stage 5 — Scheduler and background-worker reliability
**Target window:** 2026-12-22 to 2026-12-25.

- Map Render worker, GitHub Actions scheduled runner, and any legacy Supabase Cron jobs.
- Confirm which scheduler is authoritative for each job.
- Prevent duplicate execution using existing persistent job state, leases, and idempotency keys.
- Reduce unnecessary lease/status/health polling without weakening crash recovery.
- Deactivate a legacy Cron job only after proving its replacement is enabled and has completed successful runs.
- Preserve the GitHub Actions paper runner’s core functionality and best-effort schedule semantics.

**Exit criteria:** no unintended duplicate jobs, persistent recovery works, and all required scheduled paper tasks remain operational.

### Stage 6 — Intelligent caching and automatic cleanup
**Target window:** 2026-12-25 to 2026-12-29.

- Reuse bounded in-process/TTL caches for repeated market reads and calculations.
- Define cache invalidation and stale-data rules explicitly.
- Monitor memory and avoid unbounded caches.
- After a trade closes, persist the final fill, fees, realized P/L, ledger movement, and compact decision/cycle summary before cleanup.
- Delete only verified temporary scan snapshots, intermediate calculations, and expired disposable records according to explicit retention rules.
- Keep open positions, active/incomplete cycles, paper orders/fills, cash movements, risk state, scheduler state, audit evidence needed for diagnosis, and required backtest data.
- Failed or interrupted cycles must remain recoverable/diagnosable; cleanup must never treat them as completed.
- Make cleanup idempotent, auditable, retryable, and protected against deleting referenced records.

**Exit criteria:** cleanup tests prove ledger and active-state integrity; caches reduce repeated reads without stale trading decisions.

### Stage 7 — Final validation, backup, fallback, and release
**Target window:** 2026-12-29 to 2027-01-05. **Final review:** 2027-01-06.

- Run lint, unit, integration, migration, and regression tests.
- Verify database integrity, trade ledger reconciliation, open positions, scheduler jobs/leases, and market-data readiness.
- Restore a sample archive from R2 and compare manifest/checksum/row counts.
- Verify Render health and GitHub Actions workflow execution.
- Compare uncached and cached egress with Stage 1 baseline using equivalent billing-period/usage windows.
- Compare DB/table/index storage separately from egress.
- Prepare and test rollback steps.
- Keep Neon PostgreSQL as a documented compatibility/fallback option only. No Neon cutover without separate explicit approval and a tested migration/cutover plan.
- Do not claim production completion from local tests alone.

**Exit criteria:** full paper pipeline works, no protected data loss, rollback is documented, and actual before/after metrics are reported.

## Protected components — no behavior changes

- Gemini AI analysis and configured provider fallback order.
- Existing strategy families, entry/exit rules, and walk-forward selection.
- Risk management, sizing, daily-loss lock, exposure limits, and kill switch.
- Paper ledger, virtual cash, positions, fills, FIFO lots, and performance accounting.
- Bitbank public market-data integration and required freshness/quality checks.
- Dashboard features, authentication, RLS, and security boundaries.
- GitHub Actions paper runner's essential functionality.
- Render execution flow and scheduler recovery.

Keep `TRADING_MODE=paper` and `LIVE_TRADING_ENABLED=false`. No stage may introduce live order submission.

## Retention and deletion policy

- **Never delete:** open positions, orders/fills, cash movements, realized P/L history, risk state, active scheduler state/leases, or data required to reproduce/validate backtests.
- **Archive before removal:** historical candles and any research dataset needed later.
- **Delete only after verification:** disposable temporary scan/intermediate records whose purpose and references are understood.
- Require backup, archive verification, reader cutover, restore test, and rollback readiness before any historical source deletion.
- PostgreSQL DELETE does not necessarily reclaim disk space immediately. Plan and measure safe space reclamation separately; do not run disruptive maintenance blindly.

## Success metrics

| Metric | Goal |
|---|---|
| Supabase uncached egress | Stay safely below plan quota; target <=80% of quota |
| Supabase cached egress | Stay safely below plan quota; target <=80% of quota |
| Duplicate API/database reads | Reduce materially; measure against baseline |
| Required market-data coverage | 100% of selector/execution requirements |
| Paper ledger | Zero data loss; reconciliation passes |
| Active positions and risk state | Zero data loss |
| Dashboard | All existing features operational |
| Scheduler | No unintended duplicate execution; recovery verified |
| R2 archive | Manifest/checksum/restore verification passes |
| Database size | Engineering target below 150 MB, subject to actual retained operational data and measured reclamation |

The <=80% quota target is an internal safety buffer, not a Supabase-published limit. Do not promise a specific egress percentage until Stage 1 baseline is measured. R2 Free Tier limits and pricing can change; verify current official pricing before provisioning and monitor storage and operation counts.

## Stage completion and change-control rules

For every stage:
1. Inspect the current repository and production state; do not rely on stale chat summaries alone.
2. Make the smallest safe code change that achieves the stage goal.
3. Commit changes to GitHub with a clear stage-specific message.
4. Run relevant automated tests and record exact results.
5. Verify database integrity and protected-component behavior.
6. Deploy only after regression checks; verify Render health and GitHub Actions where applicable.
7. Record changed files, commit SHA, tests, deployment status, remaining risks, and next stage.
8. If verification fails, stop the rollout and use the documented rollback; do not continue to destructive work.

No destructive production database change without verified backup, successful migration/read parity, restore test, and explicit cutover approval.

## Handoff instructions for future ChatGPT sessions

When continuing this project in a new chat:
1. Read this roadmap in the repository README and this file: `docs/EGRESS_DATABASE_RELIABILITY_ROADMAP.md`.
2. Inspect the latest GitHub commits, stage reports, workflow runs, and current Render/Supabase state. Do not assume a stage is complete just because it is listed here.
3. Identify the latest verified completed stage from committed evidence.
4. Continue with the next incomplete stage, one stage at a time, without asking the user to repeat the plan.
5. Do not claim background work is running. Report only actions actually performed and verified.
6. Preserve paper-only mode and every protected component.

**Stage 2.5 — PostgreSQL readiness query narrowing (2026-12-07; complete and deployed):** PR [#127](https://github.com/sannypro/sanny-crypto-ai-trader/pull/127) merged as `10ea73a2` and Render deployment `dep-dcb3jngae00c73elvlrg` became Live at 2026-12-07 04:46:57 UTC. The SQL now drops the wide JSON payload after extracting required fields, retains payload-timestamp deduplication, and combines candle counts, OHLC checks, gap checks, monotonicity, and timestamp ranges into one ordered aggregation. A bounded production `EXPLAIN ANALYZE` on `btc_jpy` measured ~1.64 s with ~4.3 MB external sort on the old query; the optimized warm-cache plan measured ~902 ms with an in-memory ~1.8 MB sort and no temp spill. After deployment, the new `pg_stat_statements` query had 4 calls, mean ~1,421 ms and max ~1,465 ms. The old query's cumulative 64-call mean was ~2,728 ms, but these are not equivalent time windows/cache conditions and must not be reported as a controlled reduction. Old/new SQL result parity matched for `btc_jpy`, `astr_jpy`, and `atom_jpy` across all 1m/5m/15m counts, timestamp ranges, and quality metrics. A two-pair batch-query experiment was slower (~4.13 s) and spilled ~2.7 MB, so batching was rejected. No schema, index, or data changes were made. CI (Ruff/Pytest), dashboard Tailwind build, and secret-history audit all passed; Render health returned repeated 200s and startup confirmed paper mode with live trading disabled.

**Stage 2.6 — Reuse auto-entry candle frames (complete and deployed):** PR [#129](https://github.com/sannypro/sanny-crypto-ai-trader/pull/129) merged as `aa20a01a`; Render deployment `dep-dcb3rem7bikc73agto40` became Live at 2026-12-07 05:03:07 UTC. CI passed (Ruff + 433 tests), dashboard Tailwind build and secret-history audit passed. The new instance returned repeated `/api/v1/health` 200s and startup confirmed paper mode with live trading disabled. The auto-entry cycle now loads one 250-candle-per-timeframe closed frame set and reuses it for Gemini's 60-candle snapshot and Python's 250-candle strategy research. `StrategyResearchService` keeps its normal DB-read fallback for all other callers. The parity test confirms that `BacktestService.load_frames(limit=250)` produces the same frame set as the standalone strategy-research repository path. This removes up to three duplicate timeframe reads per Python-approved pair (up to nine at the configured three-pair capacity). Walk-forward readiness summary and its 12,000-candle history path are unchanged. No strategy, risk, ledger, schema, scheduler, or trading-mode changes were made.

**Stage 2.7 — Reuse the auto-entry news snapshot (complete and deployed):** PR [#130](https://github.com/sannypro/sanny-crypto-ai-trader/pull/130) merged as `1a7e06ac`; Render deployment `dep-dcb3tkm8bjmc739urjbg` became Live at 2026-12-07 05:07:51 UTC. CI passed (Ruff + 435 tests), dashboard Tailwind build and secret-history audit passed. The new instance returned repeated `/api/v1/health` 200s and startup confirmed paper mode with live trading disabled. Auto-entry now performs one ordered 200-article read after news refresh and shares the same first 50 rows with Gemini snapshots and all 200 with Python news guards. At the configured three-pair capacity, this reduces up to six news reads to one. News ordering, Gemini's first-50 filter, and Python's fail-closed news guard are covered by tests. No egress percentage is claimed without comparable usage evidence.

**Stage 2.8 — Batch news ingestion writes (complete and deployed):** PR [#131](https://github.com/sannypro/sanny-crypto-ai-trader/pull/131) merged as `16fc301a`; Render deployment `dep-dcb3vnm8bjmc739ut970` became Live at 2026-12-07 05:12:10 UTC. CI passed (Ruff + 435 tests), dashboard Tailwind build and secret-history audit passed. `SQLAlchemyNewsRepository.append_many()` now performs one multi-row insert per feed and, only if pre-existing duplicate IDs are found, one bounded `UPDATE` for their last-seen timestamps. Duplicate `fetched_at_ms` advances monotonically; `first_seen_at_ms` and payload provenance are unchanged. Existing fallback behavior remains for repositories without the batch method. No schema change was made. The 5,245 insert calls and 3,488 duplicate timestamp updates are historical cumulative counters; no post-deploy ingestion cycle has yet established a measured reduction.

**Stage 2.9 — Batch stream transaction writes and retry-safe quality state (complete and deployed):** PR [#132](https://github.com/sannypro/sanny-crypto-ai-trader/pull/132) merged as `14e4e2c5`; Render deployment `dep-dcb435e7bikc73ah8jg0` became Live at 2026-12-07 05:19:33 UTC. CI passed (Ruff + 440 tests), dashboard Tailwind build and secret-history audit passed. The new instance returned repeated `/api/v1/health` 200s and startup confirmed paper mode with live trading disabled. The processor now supports bounded multi-row Socket.IO trade batches with returned inserted IDs and feeds only newly persisted trades to the candle aggregator. `DataQualityGate` event-ID/timestamp/sequence state commits only after successful persistence; tests verify failed writes remain retryable. No schema change was made. The new multi-row trade SQL has not yet been observed in production query stats, so no runtime round-trip reduction is claimed.

**Stage 2.10 — Multi-row REST/backfill candle writes (complete and deployed):** PR [#133](https://github.com/sannypro/sanny-crypto-ai-trader/pull/133) merged as `08247733`; Render deployment `dep-dcb456c0916s73ebcb80` became Live at 2026-12-07 05:23:50 UTC. CI passed (Ruff + 440 tests), dashboard Tailwind build and secret-history audit passed. The new instance returned health 200 and startup confirmed paper mode with live trading disabled. `append_events()` and `append_events_with_ids()` now share a bounded multi-row `VALUES` helper (100 rows per statement, 900 bind parameters) and `RETURNING event_id` for accurate inserted counts. Post-deploy `pg_stat_statements` shows a multi-row shape with 58 input rows per statement (24 calls, 24 inserted rows in the sample); another shape used 10 input rows per statement. The old single-row query counter was unchanged between two post-deploy samples. This is a small sample, not a measured egress percentage.

**Stage 2.11 — Recent REST candle ID cache (complete and runtime-validated, 2026-12-07):** The processor uses a separate bounded 500,000-entry LRU for recent `rest_historical` candle IDs inside the rolling one-hour refresh window. IDs enter the cache only after a successful persistence or confirmed DB duplicate; failed writes do not poison it. It remains separate from the 100k general quality-gate cache, and older backfill history bypasses it. Existing tests cover repeated batch suppression after quality-gate eviction, failed-write retry safety, and strict capacity. On Render instance `srv-dc992o7lk1mc73e6o2og-dlzdp`, multiple complete 43/43-pair 1-minute refresh cycles ran with zero request failures. Recent cycles accepted 43–86 new candle rows and classified 2,451–2,494 rows as duplicates in the repeated rolling window. The 5m/15m refresh completed all 86 requests with zero failures. Memory stayed around 184.6–187.2 MB during the observed warm-up period; health checks returned 200. The 1m refresh still took approximately 77–106 seconds against its configured 60-second cadence, so no cadence or concurrency change was made. The observed duplicate suppression is not a measured egress percentage.

**Stage 2.11 exit criteria:** implementation tests and CI passed in PR [#134](https://github.com/sannypro/sanny-crypto-ai-trader/pull/134); Render deployment became Live and repeated full refresh cycles were observed. No schema/index changes, strategy changes, or trading-mode changes were made. Keep `TRADING_MODE=paper` and `LIVE_TRADING_ENABLED=false`. The prior-cycle organization Usage attribution remains an open Stage 1 measurement limitation.


**Stage 2.12 — Direct PostgreSQL candle row selection (complete and deployed):** Production query-plan testing found that the current narrow `DISTINCT ON` selector followed by a primary-key join performed 1,000 individual primary-key lookups. On the same `btc_jpy` 1-minute query with a 1,000-row limit, the old shape measured 819 ms and 5,491 shared-buffer hits; selecting the complete latest-revision rows directly through `DISTINCT ON` measured 2.5 ms and 491 hits. The branch `stage2-12-direct-candle-history-select` changes only the PostgreSQL candle-history statement and its SQL-compilation regression test. The ordering remains timestamp descending, then received timestamp descending, then event ID descending; pair, interval, closed-candle filter, optional time bounds, and LIMIT are preserved. This is a single warm-cache EXPLAIN experiment, not a universal latency guarantee or an egress percentage. PR [#135](https://github.com/sannypro/sanny-crypto-ai-trader/pull/135) merged as `a2c4a57b`; CI passed (Ruff, pytest, Tailwind build, secret-history audit). Render deployment `dep-dcb4eubbc2fs73f6nlc0` became Live at 2026-12-07 05:44:44 UTC; the new instance passed repeated `/api/v1/health` 200 checks and startup confirmed `trading_mode=paper` and `live_trading_enabled=False`. No schema/index changes were made.

**Stage 2.13 — PostgreSQL planner statistics (complete, 2026-12-07):** Investigation across BTC, ETH, XRP, and MASK 1-minute queries plus BTC 5-minute and ETH 15-minute queries found the same severe underestimation before tuning: planner row estimates were 73–301 while the 1-minute LIMIT queries returned 12,000 rows. The root cause was insufficient cross-column statistics for `pair` and the JSON interval expression. Added extended statistics `market_events_pair_interval_stats` using MCV, dependencies, and ndistinct, then increased the statistics target to 500 and re-ran `ANALYZE public.market_events`. The MCV list grew from 100 to 150 entries. Post-tuning estimates were close for the tested 1-minute queries: BTC 12,301 vs 12,000; ETH 11,939 vs 12,000; XRP 12,177 vs 12,000; MASK 9,801 vs 12,000. ETH 15-minute estimate was 1,188 vs 1,176 actual; BTC 5-minute estimate was 2,973 vs 3,530 actual. The existing partial index remains the chosen access path. No new index, table column, or row data was added. Query execution time varied across samples (including cold reads/concurrent load), so no latency or egress savings are claimed.

The production migrations are versioned in `supabase/migrations/20261207061342_market_events_pair_interval_planner_stats.sql` and `supabase/migrations/20261207061508_increase_market_events_pair_interval_stats_target.sql`, matching the applied Supabase migration history. These changes only add planner metadata and refresh statistics; no strategy, risk, ledger, or order execution behavior changed. Keep `TRADING_MODE=paper` and `LIVE_TRADING_ENABLED=false`.

**Immediate next action:** Observe planner estimates and query performance under normal workload after the statistics refresh, and monitor statistics freshness as new market events arrive. Continue investigating the 1-minute 43-pair refresh duration (77–106 seconds versus its 60-second cadence) without changing concurrency or schedule until exchange rate-limit and scheduler overlap are understood. Query counters remain cumulative; do not claim a measured egress percentage. Keep paper mode and live trading disabled.

**Post-Stage 2.13 production observation — 2026-12-07 06:21 UTC (interim; Stage 2 remains open):** The current main commit `93226c90701b85c623b4565edd5579b462ffeab8` is deployed on Render as `dep-dcb4v8cs728c739m9mvg` (Live at 06:19:25 UTC); Supabase project `zseotgdiktzgidbuncjt` reports `ACTIVE_HEALTHY`. A read-only production check found `market_events` at 922,340 estimated live rows and 1,772 dead tuples. The extended statistic `market_events_pair_interval_stats` exists with target 500; `last_analyze=06:15:43 UTC` and `n_mod_since_analyze=1,274` at observation time. Fresh production `EXPLAIN (ANALYZE, BUFFERS)` checks used the existing `ix_market_events_pair_interval_closed_ts_v2` index and no temp blocks: BTC 1m estimated 15,747 index rows vs 12,000 actual (LIMIT 12,000; 530.8 ms); BTC 5m estimated 3,131 vs 3,530 actual (361.6 ms); ETH 15m estimated 1,213 vs 1,176 actual (132.9 ms). These are bounded warm-cache observations, not general latency guarantees. Render logs show the 43-pair 1m refresh varies from about 77 to 167 seconds against its 60-second cadence; the latest observed cycle took 133.1 seconds with zero request failures. The 43-pair 5m/15m refresh took 306.2 seconds for 86 requests with zero failures. Do not increase concurrency or change cadence yet: inspect shared Bitbank request-limiter behavior, fast/slow refresh-loop contention, and scheduler overlap first. No code, schema, trading, or scheduler configuration was changed during this observation. No egress reduction percentage is claimed.

**Roadmap alignment:** The API + bounded cache + Supabase operational/hot data + optional private R2 archive + one historical-data access boundary recommendation belongs to Stage 4, not a reason to skip the remaining Stage 2 and Stage 3 work. Stage 4 must preserve the current selector coverage and restore/parity requirements. R2 provisioning, archive writes, reader cutover, and source-row deletion remain deferred until Stage 4's audit and explicit cutover gates. Do not duplicate completed Stage 2 work.

**Next action:** Continue Stage 2's post-planner-statistics observation over additional normal workload samples. Confirm statistics freshness remains acceptable and compare representative query plans again after more inserts. Separately determine why the 1m refresh sometimes exceeds its 60-second cadence and whether the independent 5m/15m loop's shared rate limiter is contributing. Do not claim Stage 2 complete or begin destructive archive work until this follow-up is resolved and its evidence is recorded. Keep `TRADING_MODE=paper` and `LIVE_TRADING_ENABLED=false`.

**Stage 2.14 — Protect 1m REST refresh capacity (merged, deployed, runtime observed):** PR [#139](https://github.com/sannypro/sanny-crypto-ai-trader/pull/139) adds a separate two-slot cap for lower-priority Bitbank REST traffic (5m/15m refresh, historical backfill, and other public reads). The freshness-critical 1m refresh bypasses that lower-priority cap but still uses the same global four-request semaphore and 300 ms request-start pacing. This does not increase the request-start rate or total in-flight cap. PR CI passed and the change was deployed. The 1m REST call timing later averaged 575 ms in a production sample. Backfill readiness checks on 2026-12-07 found zero pairs needing history and attempted zero tasks, so the reserved REST capacity has not yet been validated under a real active backfill workload. Do not claim a measured egress reduction.

**Stage 2.15 — Separate REST fetch time from candle-ingest time (merged and deployed):** PR [#140](https://github.com/sannypro/sanny-crypto-ai-trader/pull/140) adds average/p95/max duration metrics for each `get_candlesticks` call and each `processor.ingest_candles` call. A production 1m phase took 142.6 seconds while REST fetch average was 573 ms and candle-ingest average was 5,768 ms (p95 6,266 ms, max 13,016 ms). The large gap showed the delay was not primarily the Bitbank request itself.

**Stage 2.16 — Split write-lock wait from repository persistence (merged and deployed):** PR [#141](https://github.com/sannypro/sanny-crypto-ai-trader/pull/141) adds internal, non-serialized timing diagnostics to `IngestSummary`. Production observations for the 1m refresh showed about 4,125 ms average wait for the shared market-data write semaphore and 1,289 ms average repository persistence; the 5m/15m phase showed about 4,306 ms average lock wait and 1,232 ms persistence. A later stable 1m cycle took 129.1 seconds with 3,898 ms average lock wait and 1,257 ms persistence. A 1m-only cycle without the slow refresh running took about 81.5 seconds and showed roughly 1.8 seconds average lock wait. These samples indicate contention between fast and slow candle ingestion under the single-writer lock. The measurements are observational, not an egress percentage or a universal latency guarantee.

**Stage 2.17 — Priority write gate experiment (reverted):** PR [#142](https://github.com/sannypro/sanny-crypto-ai-trader/pull/142) attempted to let live events and 1m candle writes pass queued 5m/15m writes while admitting a normal write after a bounded priority streak. After deployment, the new instance did not emit candle-refresh progress for more than 100 seconds, unlike the previously observed progress within about 30 seconds. The precise cause was not isolated. The change was rolled back in PR [#143](https://github.com/sannypro/sanny-crypto-ai-trader/pull/143). Rollback CI passed (CI and Tailwind build), Render deploy `dep-dcb5dek9v7es738h6l30` became Live at 06:49:43 UTC, the replacement instance passed health checks and confirmed `trading_mode=paper` / `live_trading_enabled=False`, and the restored 1m refresh completed 43/43 pairs in 129.1 seconds with zero failures. Do not reuse the same condition-based priority gate without a redesigned FIFO implementation and stress tests.

**Stage 2.18 — Batch candle ingestion across pairs (merged, deployed, runtime-validated):** PR [#144](https://github.com/sannypro/sanny-crypto-ai-trader/pull/144) changes the refresh worker to fetch bounded groups of four pairs, then pass the combined recent closed candles to one `ingest_candles` call. It reduces expected single-writer lock acquisitions and database transactions from one per pair to roughly one per four pairs, while preserving per-pair/timeframe REST failure isolation, existing request pacing, pair-fetch concurrency, lookback, closed-candle filtering, event IDs, and dedupe behavior. A failed batch write is counted against the affected pairs and retried on a later refresh. No schema, trading strategy, risk, ledger, or order-execution changes were made. CI passed (pytest, Ruff, Tailwind build, secret-history audit).

Render deployment `dep-dcb5gkss728c739mt6ig` became Live at 2026-12-07 06:56:43 UTC on instance `srv-dc992o7lk1mc73e6o2og-zgqld`. Startup confirmed `trading_mode=paper` and `live_trading_enabled=False`; health returned 200. Production observations:
- 1m cycle #1, overlapping the 5m/15m phase: 43/43 pairs, 43 requests, 11 ingestion batches, 61.7 seconds, zero failures; 2,537 selected candles, 38 accepted, 2,499 duplicates; request average 653 ms, ingest average 3,864 ms, write-lock wait average 1,860 ms, repository persistence average 1,997 ms.
- 5m/15m phase: 43/43 pairs, 86 requests, 11 ingestion batches, 64.1 seconds, zero failures; 602 selected candles, 86 accepted, 516 duplicates; request average 519 ms, ingest average 2,901 ms, write-lock wait average 1,638 ms, repository persistence average 1,261 ms.
- 1m cycle #2, after the slow phase completed: 43/43 pairs, 43 requests, 11 ingestion batches, 40.9 seconds, zero failures; 2,537 selected candles, 43 accepted, 2,494 duplicates; request average 624 ms, ingest average 2,004 ms, write-lock wait average 809 ms, repository persistence average 1,190 ms.
- Memory rose from about 118 MB during startup to about 144 MB and remained flat across the observed samples.

Compared with the prior stable single-pair-ingest observations (1m 129.1 seconds; 5m/15m 265.6 seconds), these first production cycles are substantially faster. The first 1m cycle overlapped the slow refresh and completed just above the configured 60-second cadence; the second completed below it. Treat these as early samples, not a universal latency guarantee or an egress percentage. Backfill readiness checks found zero pending pairs and attempted zero tasks, so fairness under active historical backfill remains unverified.

**Immediate next action:** Continue monitoring multiple refresh cycles, especially a cycle where historical backfill actually has work. Verify 43/43 completion, zero request/ingest failures, 11-batch behavior, live ticker/trade ingestion health, request pacing, write-lock wait, repository persistence, memory, and 1m cadence. Do not change batch size until these observations are stable. Stage 2 remains open; no archive cutover or destructive data deletion is authorized. Keep `TRADING_MODE=paper` and `LIVE_TRADING_ENABLED=false`.


**Stage 2.18 — extended post-deploy observation (2026-12-07 07:08 UTC):** Additional Render logs from the batched-ingestion rollout show the improvement persisting across subsequent full refreshes. On the replacement instance, six further 1m phases completed 43/43 requests with zero REST failures and zero ingest-batch failures; observed durations were 38.3–41.2 seconds. Their average write-lock wait ranged from 539–840 ms and repository persistence from 1,176–1,207 ms. A subsequent 5m/15m phase completed all 86 requests in 63.6 seconds with zero REST or ingest-batch failures and 11 ingestion batches. Earlier first cycles during rollout/overlap were slower (61.1–61.7 seconds for 1m); the observed later 1m cycles remained below the configured 60-second cadence. This is encouraging repeated production evidence, but it is still a bounded observation window, not an SLO guarantee or an egress percentage.

The 07:00 and 07:05 Supabase-cron readiness scans both completed successfully with pairs_needing_history=0, readiness_query_failures=0, and tasks_attempted=0. Consequently, the lower-priority capacity reservation and batched ingestion path have still not been exercised while historical backfill has actual tasks. The available logs in this window also do not establish end-to-end live ticker/trade ingestion freshness; keep that check open rather than infer it from candle refresh success.

**Next action:** Preserve the current batch size, concurrency, global request pacing, and cadence while collecting evidence from a real backfill workload and independently validating ticker/trade freshness. No schema/index change, archive cutover, source-row deletion, or trading-mode change is justified by these observations. Keep `TRADING_MODE=paper` and `LIVE_TRADING_ENABLED=false`.


**Stage 2.19 — Bitbank stream freshness and queue telemetry (implementation committed; runtime validation pending):** The stream adapter now exposes its bounded queue depth, and the stream worker records per-channel/per-pair event counts plus last receive and exchange-event timestamps. It emits a 60-second health snapshot with connection state, reconnect count, queue depth, dropped-message count, ticker/transaction pair coverage, oldest observed receive/exchange-event ages, and ingestion failures. Stream event ingestion exceptions are logged and counted per channel instead of silently terminating the worker loop; cancellation still propagates. Unit coverage checks the channel/pair counters and health log fields. This telemetry is diagnostic only: it does not change subscriptions, event ordering, queue capacity, request pacing, candle refresh, or trading behavior. Runtime validation must confirm successful connection, regular ticker and transaction events, zero/acceptable queue drops, freshness ages, and no ingest failures on Render. No active historical backfill tasks were present in the latest observation, so batching fairness under active backfill remains open. Keep paper mode and live trading disabled.

**Next action:** Deploy Stage 2.19 after CI, then inspect multiple 60-second stream health snapshots. If events are absent, diagnose subscription/connection behavior before changing queue size or stream configuration. Keep the 11-batch candle ingestion unchanged and wait for a real pending-backfill workload before declaring Stage 2.18 fully validated under contention.


## Stage 2.20 — Stream startup and connection diagnostics

Stage 2.19's CI and Render deployment succeeded, but production logs did not show the worker's connection or 60-second health messages. Startup preflight confirmed `market_data_stream_enabled=True`, while the worker is launched as a background task. Stage 2.20 adds explicit worker-start, connection-attempt, and subscription-prepared logs plus a 15-second outer connection timeout. This separates task scheduling, subscription setup, and Socket.IO connection failures without changing stream rooms, queue capacity, request pacing, candle refresh, or trading behavior. Runtime validation is pending; do not mark the stream healthy until connected and health logs are observed.


## Stage 2.21 — Background stream task lifecycle visibility

Stage 2.20's worker-level startup diagnostics were deployed, but production logs still did not contain worker-start or connection-attempt messages. The lifespan creates the stream with `asyncio.create_task`; Stage 2.21 now logs the task scheduling decision and attaches a completion callback that records cancellation, unexpected normal exit, or an unhandled exception with traceback. It also logs the disabled-by-configuration branch. This distinguishes task creation from coroutine execution/termination without changing stream subscriptions, exchange request pacing, database writes, or trading behavior. Production validation is pending.

## Stage 2.22 — Stream worker log routing and coroutine-entry diagnostics

The Stage 2.21 deployment was confirmed live. Render logs showed startup preflight with `market_data_stream_enabled=True` and the background task scheduled for 43 pairs, but no worker-start, connection-attempt, subscription, health, or task-completion logs through 08:16 UTC while health checks and candle refresh continued normally. Stage 2.22 routes worker telemetry through the same `uvicorn.error` logger used by lifespan diagnostics and adds an application-level log at coroutine entry. This distinguishes task execution from package-logger routing without changing stream subscriptions, Socket.IO connection behavior, database writes, candle refresh, or paper trading. Runtime validation is pending; do not claim Bitbank streaming is healthy until connection and event/health logs are observed.


## Stage 2.23 — Bitbank stream backpressure isolation (merged, deployed; runtime observations recorded)

PR [#147](https://github.com/sannypro/sanny-crypto-ai-trader/pull/147) introduced a coalescing map for pending ticker snapshots (latest snapshot per pair) and a separate bounded FIFO for transaction events. Transaction events are serviced first, with a bounded burst so ticker state is not starved. Ticker coalescing and true ticker/transaction drops are counted separately; the legacy aggregate counter includes coalescing and must not be interpreted as lost events. Tests cover latest-ticker coalescing, transaction retention under ticker floods, separate overflow counters, and ticker service after a bounded transaction burst. Render deployment dep-dcb72bfja79c73akfr10 became Live. Production snapshots showed connected WebSocket, 43 ticker pairs, increasing ticker and transaction event counts, zero true queue drops, and zero ingestion failures. Initial snapshots still left uncertainty about ticker service fairness and queue growth, motivating Stage 2.24. No schema, strategy, risk, ledger, or order-execution changes were made.

## Stage 2.24 — Bitbank ticker service fairness (merged, deployed; runtime observation recorded)

Production evidence after Stage 2.23 showed ticker events advancing slowly while transaction traffic increased. PR [#148](https://github.com/sannypro/sanny-crypto-ai-trader/pull/148) reduced the maximum transaction burst before servicing pending ticker state from 32 to 4. The change is deliberately narrow: no queue capacities, queue data structures, persistence, schema, strategy, risk, ledger, or order-execution changes. CI passed and Render deployment dep-dcb7ej8ae00c73eqagrg became Live at 09:08:43 UTC on 2026-12-07. Subsequent health snapshots showed ticker event counts increasing from 44 to 68 over roughly three minutes, with connected=True, reconnects=0, and no observed ingestion failures. The combined queue continued to fluctuate/grow, so this improved ticker fairness but did not prove transaction throughput was sufficient.

## Stage 2.25 — Bitbank stream queue and processing diagnostics (merged, deployed; runtime validated)

PR [#149](https://github.com/sannypro/sanny-crypto-ai-trader/pull/149) added separate ticker/transaction queue depths, processed-event counters, and average/maximum event-processing duration to the periodic stream health log. CI, Ruff, pytest, Tailwind build, and secret-history audit passed. Render deployment dep-dcb7kgsipgvc73b71b30 built and became Live; the replacement instance emitted sustained health snapshots. Across the observed period, the ticker queue generally remained around 40–43 pending snapshots, while the transaction queue varied and reached 73 in one snapshot. A later sample showed ticker queue 41 and transaction queue 19; after one minute, ticker queue 42 and transaction queue 58. Processed-event counters continued increasing, but transaction backlog pressure persisted. Long-running cumulative event-processing averages at 12:34 UTC were approximately 1,508 ms for ticker and 1,680 ms for transactions; maxima were 3,753 ms and 8,045 ms respectively. These are worker processing durations, not isolated database write durations.

At 12:34:20 UTC, the recent 1m candle refresh completed 43/43 pairs in 42.4 seconds using 11 ingestion batches, with zero request or ingest failures. It selected 2,537 candles, accepted 43 and classified 2,494 as duplicates. Average request time was 691 ms, total ingest average 2,029 ms, write-lock wait average 680 ms, and repository persistence average 1,344 ms. These are a bounded production sample, not an egress percentage or a guarantee. The queue diagnostics do not yet separate stream-event semaphore wait from repository write duration, motivating Stage 2.26.

## Stage 2.26 — Isolate Bitbank stream database contention (merged; deployment/runtime verification pending)

PR [#150](https://github.com/sannypro/sanny-crypto-ai-trader/pull/150) merged as 98959cd70d04363acf59f908ee7ba7cb9fc6db63. It records ticker and transaction channel timing separately for waiting on the shared market-data write semaphore and for repository persistence, exposing average and maximum values in the periodic health log. This is diagnostics only: no queue bounds, fairness policy, schema, persistence semantics, strategy, risk, ledger, or order-execution behavior changed. CI run #1107 passed Ruff, pytest, the dashboard Tailwind build, and secret-history scanning. Render deployment dep-dcbafksipgvc73bb59hg became Live at 12:35:47 UTC. Replacement instance srv-dc992o7lk1mc73e6o2og-bpxtp completed startup, confirmed paper mode/live trading disabled, connected Bitbank for 43 pairs, and returned repeated health 200s. Its first 60-second stream health snapshot (12:36:48 UTC) reported ticker lock wait 3,052 ms average / 9,687 ms max and repository write 1,335 ms average / 1,567 ms max; transaction lock wait 1,879 ms average / 2,515 ms max and repository write 1,206 ms average / 1,258 ms max. The same instance's initial 1m candle refresh completed 43/43 pairs in 72.6 seconds with 11 batches and zero request/ingest failures; average lock wait was 1,900 ms and persistence 2,832 ms. The second stream snapshot (12:37:50 UTC) showed ticker lock wait 1,720 ms average / repository write 1,338 ms average, and transaction lock wait 1,030 ms / repository write 1,214 ms. Queue depths were ticker 43 and transactions 18, with zero true drops and zero ingest failures. After the overlapping refresh finished, the next 1m refresh completed 43/43 pairs in 42.5 seconds, with average lock wait 860 ms and persistence 1,223 ms. A third snapshot at 12:38:51 UTC showed ticker lock wait 1,113 ms average / repository write 1,293 ms average and transaction lock wait 831 ms / repository write 1,230 ms average; the transaction queue depth had fallen to 8. All three snapshots showed connected=True, reconnects=0, zero true drops, and zero ingestion failures. The worker timing averages are cumulative since process start, not per-minute percentiles. This short observation indicates shared-lock contention is material during concurrent refresh work and eases as the refresh load clears; continue a longer production observation before choosing an optimization.

**Next action:** Verify the Stage 2.26 replacement instance starts and emits lock-wait/repository-write metrics. Compare ticker and transaction lock-wait versus repository-write averages/maxima over multiple health snapshots. If semaphore wait dominates, inspect shared-writer contention and concurrent candle/backfill work before changing scheduling. If repository writes dominate, inspect SQL/database latency and transaction costs. Do not reduce queue limits or alter transaction/ticker fairness based only on queue depth. Keep TRADING_MODE=paper and LIVE_TRADING_ENABLED=false.


## Stage 2.27 — Per-health-window Bitbank stream database latency (merged, deployed; first runtime window validated)

PR [#152](https://github.com/sannypro/sanny-crypto-ai-trader/pull/152) merged as `7e27d3b9670982c1bf35b5cdc37bde4701408e8f`. It retains cumulative counters and adds independent window counters for stream ticker/transaction semaphore wait and repository write duration. The stream worker drains only window counters after each 60-second health snapshot; cumulative counters remain unchanged. Each phase/channel now logs sample count, average, and maximum for that health window. Tests cover drain/reset semantics, cumulative-counter preservation, expected averages/maxima, and zero-sample snapshots. CI passed Ruff, pytest, Tailwind build, and secret-history scan.

Render deployment `dep-dcbajfu8bjmc73a79sbg` became Live at 12:44:20 UTC on 2026-12-07. Replacement instance `srv-dc992o7lk1mc73e6o2og-gjdwd` completed startup, connected Bitbank for 43 pairs, and returned repeated `/api/v1/health` HTTP 200 responses. Paper mode remained active and live trading remained disabled.

The first 60-second window (12:45:22 UTC) recorded ticker lock-wait 4 samples / 1,318 ms average / 2,062 ms max and repository-write 4 samples / 1,412 ms average / 2,005 ms max. Transactions recorded lock-wait 16 samples / 1,614 ms average / 2,408 ms max and repository-write 16 samples / 1,249 ms average / 1,603 ms max. Queue depths were ticker 43 and transactions 9; true ticker/transaction drops and ingestion failures were zero.

This first window overlapped initial 1m and 5m/15m candle refresh phases and a scheduled backfill-readiness scan. The 1m refresh completed 43/43 pairs in 62.7 seconds with 11 batches, zero failures, 1,793 ms average lock wait, and 2,044 ms average persistence. The 5m/15m refresh completed 43/43 pairs in 65.1 seconds with 11 batches, zero failures, 1,643 ms average lock wait, and 1,293 ms average persistence. The backfill-readiness scan took 13.3 seconds, found zero pairs needing history, and attempted zero tasks. The clean follow-up window at 12:46:22 UTC, after the slow refresh/readiness work ended, showed ticker lock wait 7 samples / 349 ms average / 1,243 ms max and repository write 7 / 1,203 ms / 1,216 ms; transaction lock wait 28 samples / 354 ms average / 1,465 ms max and repository write 28 / 1,218 ms / 1,620 ms. Queue depths were ticker 43 and transactions 13; true drops and ingest failures remained zero. This indicates that lock contention is transiently elevated during overlapping background work, while repository write duration remains the larger steady per-event cost. Continue another window before any optimization.

**Next action:** Collect at least one full follow-up 60-second window after startup candle refresh and backfill-readiness work have ended. Compare the per-window ticker/transaction lock-wait and repository-write metrics, sample counts, queue depths, and true drop/failure counters. Do not change queue limits, fairness, write concurrency, schema, or trading behavior until the clean window confirms a persistent bottleneck. Keep `TRADING_MODE=paper` and `LIVE_TRADING_ENABLED=false`.



## Stage 2.27 — Additional production windows and Stage 2.28 decision (2026-12-07)

Five additional 60-second health snapshots were collected from replacement instance srv-dc992o7lk1mc73e6o2og-gjdwd:

| UTC snapshot | Ticker lock wait avg | Ticker repository write avg | Transaction lock wait avg | Transaction repository write avg | Ticker queue | Transaction queue |
|---|---:|---:|---:|---:|---:|---:|
| 12:57:35 | 339 ms | 1,192 ms | 205 ms | 1,201 ms | 42 | 11 |
| 12:58:38 | 200 ms | 1,174 ms | 338 ms | 1,195 ms | 43 | 24 |
| 12:59:38 | 680 ms | 1,174 ms | 232 ms | 1,205 ms | 40 | 21 |
| 13:00:40 | 169 ms | 1,173 ms | 345 ms | 1,204 ms | 43 | 27 |
| 13:01:43 | 515 ms | 1,174 ms | 299 ms | 1,190 ms | 43 | 37 |

Ticker sample counts were 6–7 per window; transaction repository-write sample counts were 22–27, with 25–31 transaction lock-wait samples. Every snapshot reported connected=True, reconnects=0, zero true ticker/transaction drops, and zero ingest failures. Candle refreshes continued to complete all 43 pairs in approximately 40 seconds with zero failures.

**Interpretation:** repository-write time is consistently approximately 1.17–1.20 seconds per stream event, while semaphore wait is lower and fluctuates. However, transaction queue depth rose from 11 to 37 across the five snapshots. This indicates a growing backlog despite a connected stream and no drops. Existing repository timing wraps the complete repository call; it does not separate connection-pool checkout, SQL execution, RETURNING result materialization, and transaction completion. The current evidence is not sufficient to choose a safe write-concurrency or batching change.

### Stage 2.28 — Repository write subphase and stream backlog diagnostics (next; implementation not yet started)

**Goal:** Identify which portion of the approximately 1.2-second repository call dominates and whether incoming transaction events exceed consumer service capacity.

**Scope:**
1. Add bounded per-health-window repository timing for event serialization/statement preparation, SQLAlchemy connection/transaction acquisition, database statement execution, returned-ID materialization, and transaction completion. Keep cumulative metrics if useful for compatibility; drain only the interval counters at each health snapshot.
2. Add per-window stream event arrival and processed deltas by channel, plus queue-depth start/end or high-water observations, so the transaction backlog trend can be compared with service throughput.
3. Add deterministic tests for timing-window drain/reset, phase accounting, and event arrival/processed deltas.
4. Keep existing append-only event IDs, ON CONFLICT DO NOTHING, quality-gate commit ordering, batch limits, queue bounds, transaction-priority fairness, and schema unchanged.
5. Do not increase database write concurrency, alter transaction batching, change pool sizing, or modify strategy/risk/order execution until production subphase measurements identify a specific safe optimization.

**Acceptance criteria:** CI (Ruff, pytest, dashboard build, secret-history audit) passes; Render deploy remains paper-only with live trading disabled; production logs show the new subphase metrics and per-window event deltas; at least three consecutive windows are observed to determine whether transaction queue depth is stable, rising, or falling. This stage is diagnostics only and must not claim a performance improvement.


## Stage 2.28 — Repository write subphase and stream backlog diagnostics (implemented, merged, deployed; production windows pending)

PR [#156](https://github.com/sannypro/sanny-crypto-ai-trader/pull/156) merged as `34841c7b1f07a97a59c1aaab6854e6e87b25b1f4`; merge commit `34841c7b1f07a97a59c1aaab6854e6e87b25b1f4`. Ruff passed and pytest reported 452 passed; dashboard Tailwind build and secret-history audit passed.

Render deployment `dep-dcbb89k9v7es738p9q60` became Live. Replacement instance `srv-dc992o7lk1mc73e6o2og-z2tsc` completed startup at 13:28:23 UTC, connected Bitbank for 43 pairs at 13:28:24 UTC, and returned repeated `/api/v1/health` HTTP 200 responses. Startup preflight explicitly confirmed `trading_mode=paper` and `live_trading_enabled=False`.

### Implemented diagnostics
- Repository timing window: deduplication, connection/transaction acquisition, model serialization, SQL statement preparation, SQL execution, returned-result materialization, and transaction completion. Both single-event ticker writes and batched trade/candle writes contribute metrics.
- Stream throughput window: ticker and transaction envelope arrival deltas, processed deltas, and queue depth at the start and end of each health interval.
- Repository timing counters are drained with the existing per-health-window processor snapshot; cumulative stream counters remain compatible.
- Tests cover repository phase counts and drain/reset behavior, processor aggregation of repository timing, and stream arrival/processed window fields.

No schema, connection-pool size, write concurrency, batch size, queue bounds, fairness policy, persistence semantics, strategy, risk, ledger, or order-execution behavior changed.

**Runtime status:** New instance startup and stream connection are verified, but the first Stage 2.28 health snapshot has not yet been captured. Collect at least three consecutive health windows and compare repository subphase averages/maxima, stream arrival versus processed deltas, queue start/end depths, and true drop/failure counters. Treat connection acquisition as SQLAlchemy transaction/connection acquisition (not a pure pool-checkout metric). Do not choose an optimization or claim a performance gain until these production observations are complete. Keep `TRADING_MODE=paper` and `LIVE_TRADING_ENABLED=false`.


## Stage 2.28 — Production acceptance (verified 2026-12-07)

Three consecutive per-health-window snapshots were collected from replacement instance `srv-dc992o7lk1mc73e6o2og-tzzrl`:

| UTC snapshot | Connection/transaction acquisition avg | SQL execution avg | Transaction completion avg | Ticker arrivals / processed | Transaction arrivals / processed | Ticker queue start→end | Transaction queue start→end |
|---|---:|---:|---:|---:|---:|---:|---:|
| 13:32:59 | 611 ms | 446 ms | 148 ms | 4 / 4 | 16 / 16 | 43→43 | 5→5 |
| 13:34:00 | 606 ms | 453 ms | 149 ms | 7 / 7 | 26 / 26 | 43→42 | 5→10 |
| 13:35:00 | 598 ms | 462 ms | 152 ms | 6 / 6 | 24 / 24 | 42→43 | 10→7 |

All three windows reported connected=True, reconnects=0, zero true ticker/transaction drops, and zero ingest failures. Transaction queue depth increased in the second window but fell in the third; arrivals matched processed envelopes in every window. Serialization and returned-result materialization were negligible. SQL statement preparation was also negligible on average, with one 77 ms maximum in the first sample.

**Conclusion:** the combined connection/transaction acquisition phase is consistently the largest measured subphase (~0.60 s), followed by SQL execution (~0.45 s) and transaction completion (~0.15 s). This acquisition timer currently wraps `engine.begin().__aenter__()` and therefore combines connection checkout with transaction begin; it is not a pure pool-wait metric. Stage 2.28 acceptance criteria are met. No optimization or behavior change was made.

## Stage 2.29 — Separate connection checkout from transaction begin (next)

**Goal:** determine whether the ~0.60 s acquisition phase is dominated by waiting for an SQLAlchemy pooled connection or by starting the database transaction.

**Scope:**
1. Use nested SQLAlchemy connection and transaction contexts in the existing repository write paths to time `engine.connect()` checkout separately from `connection.begin()`.
2. Keep SQL execution, result materialization, commit, and connection release as separate bounded per-health-window metrics.
3. Preserve append-only event IDs, conflict handling, transaction boundaries, batch size, quality-gate ordering, pool sizing, and all stream queue/fairness behavior.
4. Add deterministic tests for timing phase counts, exception/rollback handling, and connection cleanup.
5. Do not increase pool size or write concurrency until measurements prove checkout saturation and a safe capacity change is justified.

**Acceptance criteria:** CI and security checks pass; Render remains paper-only with live trading disabled; three consecutive production windows show connection checkout, transaction begin, SQL execution, commit, and connection release separately; no drops or ingest failures are introduced.


## Stage 2.29 — Separate connection checkout from transaction begin (implemented, merged, deployed; production acceptance complete)

PR [#159](https://github.com/sannypro/sanny-crypto-ai-trader/pull/159) merged and deployed. CI passed Ruff, pytest, dashboard build, and secret-history checks. The implementation adds a shared async write-transaction context manager that times `engine.connect().__aenter__()` as connection checkout, `connection.begin().__aenter__()` as transaction begin, transaction exit as commit/rollback completion, and connection-context exit as release. Both single-event and batch write paths use it. Tests cover successful phase metrics, batch metrics, worker log fields, and a forced SQL execution failure followed by rollback, connection cleanup, and a successful retry. No schema, pool sizing, write concurrency, batching, queue/fairness, persistence, or trading behavior was changed.

Render deployment `dep-dcbbeb29lscs73bjjoug` became Live. Replacement instance `srv-dc992o7lk1mc73e6o2og-2ltwl` completed startup, connected Bitbank for 43 pairs, returned repeated health HTTP 200 responses, and remained paper-only (`trading_mode=paper`, `live_trading_enabled=False`).

### Production acceptance (2026-12-07)

The initial health snapshot at 13:42:12 UTC measured connection checkout average 631 ms (41 samples; max 1,048 ms), transaction begin 0 ms rounded, SQL execution 464 ms (61 samples; max 872 ms), transaction completion 158 ms (41 samples; max 391 ms), and connection release 0 ms rounded. This initial window likely overlapped startup refresh work, so three later consecutive health windows were used for acceptance:

| UTC snapshot | Checkout avg / max | Transaction begin avg / max | SQL execution avg / max | Transaction completion avg / max | Connection release avg / max |
|---|---:|---:|---:|---:|---:|
| 14:02:39 | 609 / 1,049 ms | 0 / 0 ms | 471 / 876 ms | 154 / 346 ms | 0 / 1 ms |
| 14:03:40 | 603 / 905 ms | 0 / 0 ms | 461 / 754 ms | 150 / 153 ms | 0 / 1 ms |
| 14:04:44 | 605 / 934 ms | 0 / 0 ms | 458 / 586 ms | 153 / 293 ms | 0 / 0 ms |

Zero-millisecond values are timer rounding, not a claim that the operations take literally no time. The checkout measurement wraps `engine.connect().__aenter__()` and may include pool wait, pre-ping/validation, or physical connection establishment; it must not be interpreted as pure pool queue wait.

Per-window stream throughput remained healthy:

| UTC snapshot | Ticker arrived / processed | Transactions arrived / processed | Ticker queue start→end | Transaction queue start→end |
|---|---:|---:|---:|---:|
| 14:02:39 | 10 / 10 | 39 / 39 | 43→43 | 39→25 |
| 14:03:40 | 7 / 7 | 28 / 28 | 43→41 | 25→16 |
| 14:04:44 | 5 / 5 | 21 / 21 | 41→43 | 16→19 |

All three windows reported connected=True, reconnects=0, zero true ticker/transaction drops, and zero ingest failures. Candle refreshes completed 43/43 pairs in approximately 40 seconds with zero request or ingest failures. Across the observed windows there is no sustained transaction-queue growth.

**Conclusion:** connection checkout is the largest measured subphase (~603–609 ms average), followed by SQL execution (~458–471 ms) and transaction completion (~150–154 ms). Transaction begin and connection release round to approximately zero milliseconds. Stage 2.29 production acceptance is complete. No performance optimization or database/pool configuration change was made.

### Stage 2.30 — SQLAlchemy pool lifecycle diagnostics (next)

**Goal:** explain the persistent ~0.60-second connection checkout duration without assuming that it is caused by pool saturation.

**Scope:**
1. Add bounded, low-overhead SQLAlchemy pool lifecycle instrumentation for connection creation, checkout, check-in, invalidation, and pre-ping/validation where the SQLAlchemy event hooks can reliably expose it.
2. Correlate pool lifecycle events with the existing `repository_connection_acquire` timer. If a pool event cannot distinguish queue wait from pre-ping/validation, explicitly retain that ambiguity rather than infer a cause.
3. Keep metrics per health window, with bounded counters/timers and no unbounded per-connection labels or high-cardinality logging.
4. Add deterministic tests for event registration, metric aggregation/drain, and safe behavior when optional pool event details are unavailable.
5. Preserve pool settings, `pool_pre_ping`, connection lifecycle, transaction boundaries, write concurrency, queue bounds/fairness, persistence semantics, schema, and trading behavior.

**Acceptance criteria:** Ruff, pytest, dashboard build, and secret-history audit pass; Render remains paper-only with live trading disabled; production logs expose pool lifecycle metrics alongside checkout timing for at least three consecutive windows. No pool or concurrency tuning is included in this diagnostic stage. Keep `TRADING_MODE=paper` and `LIVE_TRADING_ENABLED=false`.


## Stage 2.30 — SQLAlchemy pool lifecycle diagnostics (implemented, merged, deployed; production acceptance complete)

PR [#161](https://github.com/sannypro/sanny-crypto-ai-trader/pull/161) merged as `e3b9ef32785116e471cb7d9291a1c836e6b6b2d5` and deployed as `dep-dcbbubrbc2fs73fh9af0` (Live). CI passed Ruff, 454 pytest tests, dashboard Tailwind build, and secret-history audit.

Implementation:
- Register bounded SQLAlchemy pool event listeners for `connect`, `checkout`, `checkin`, `invalidate`, `soft_invalidate`, `close`, and `reset`.
- Record physical connection age at checkout and drain per-health-window pool counters through the existing stream timing path.
- Emit `Bitbank database pool window` beside repository write phase and stream throughput logs.
- Remove listeners when the repository closes. Injected/shared engine ownership is preserved; no pool, pre-ping, concurrency, transaction, queue, persistence, schema, or trading setting was changed.
- SQLite integration tests verify lifecycle counters, metric draining, and listener cleanup.

### Production acceptance (2026-12-07)

Replacement instance `srv-dc992o7lk1mc73e6o2og-ndgkr` completed application startup, connected Bitbank for 43 pairs, returned repeated health HTTP 200 responses, and reported `trading_mode=paper`, `live_trading_enabled=False`.

Three consecutive pool lifecycle windows:

| UTC snapshot | Pool connects | Checkouts / check-ins / resets | Invalidations / soft invalidations / closes | Connection age avg / max |
|---|---:|---:|---:|---:|
| 14:16:34 | 3 | 69 / 69 / 69 | 0 / 0 / 0 | 29,921 / 77,618 ms |
| 14:17:35 | 0 | 66 / 66 / 66 | 0 / 0 / 0 | 89,746 / 122,029 ms |
| 14:18:35 | 0 | 66 / 66 / 66 | 0 / 0 / 0 | 153,191 / 185,543 ms |

A fourth observation at 14:19:37 recorded 0 pool connects, 68 checkouts, 68 check-ins, 68 resets, zero invalidations/soft invalidations/closes, and connection age average/max 212,115 / 244,544 ms. This indicates reuse of a small set of established connections during the observed windows, not recurring physical connection churn.

Repository subphase timings stayed consistent:

| UTC snapshot | Connection checkout avg / max | SQL execution avg / max | Transaction completion avg / max |
|---|---:|---:|---:|
| 14:16:34 | 605 / 901 ms | 466 / 784 ms | 152 / 231 ms |
| 14:17:35 | 609 / 954 ms | 454 / 508 ms | 150 / 154 ms |
| 14:18:35 | 605 / 949 ms | 465 / 848 ms | 153 / 294 ms |
| 14:19:37 | 606 / 987 ms | 468 / 807 ms | 153 / 286 ms |

Pool event hooks do not expose a reliable pure pool-wait duration or pre-ping duration. The existing `engine.connect().__aenter__()` timer remains composite; connection age is the age of the physical connection at checkout, not time spent waiting to check it out. Do not infer pool saturation from these measurements.

### Stream throughput signal observed during acceptance

The 14:17:35, 14:18:35, and 14:19:37 throughput windows showed transaction queue depth 3→0, 0→17, and 17→35 respectively. In those same windows, the worker processed all 19, 21, and 30 transaction events delivered to it; ticker events were also fully processed (15/15, 10/10, 7/7). True ticker/transaction drops and ingest failures remained zero. The queue growth despite complete processing of delivered events suggests upstream queue accumulation during sustained arrivals; the current consumer counters do not by themselves quantify raw websocket enqueue rate. Treat this as a separate stream-capacity signal, not evidence that pool checkout is the cause.

**Conclusion:** Stage 2.30's diagnostic acceptance criteria are complete. The pool is reusing established connections without observed invalidation or connection churn, while the composite connection checkout remains ~0.60 seconds. No pool or concurrency tuning was applied.

## Stage 2.31 — Bitbank producer/consumer backlog diagnostics (implemented, merged, deployed; acceptance complete)

PR [#163](https://github.com/sannypro/sanny-crypto-ai-trader/pull/163) merged as `2cf616478b2a3cc428e58e63506c378dda066709` and deployed as `dep-dcbc42q9lscs73bkp9og` (Live). CI passed Ruff, 455 pytest tests, Tailwind build, and secret-history audit.

- Added per-channel raw websocket message, queue-add, dequeue, ticker coalescing, true-drop, queue high-water, and oldest-pending-age counters.
- Six production windows showed transaction raw/dequeued counts and queue depths: 41/16 (25 pending), 20/30 (15), 82/24 (73), 144/62 (155), 86/145 (96), and 58/95 (59). Queue high-water peaked at 158 and oldest pending age reached about 66 seconds.
- Ticker queue stayed bounded at 43 pairs with high coalescing and zero true drops. Transaction drops and ingest failures were zero.
- Queue growth was burst-driven; the worker drained backlog when dequeue throughput exceeded new arrivals. No queue, concurrency, pool, or persistence setting changed.

## Stage 2.32 — Transaction envelope, queue residence, and ingest-outcome diagnostics (implemented, merged, deployed; acceptance complete)

PR [#166](https://github.com/sannypro/sanny-crypto-ai-trader/pull/166) added queue residence and transaction-records-per-envelope metrics. PR [#168](https://github.com/sannypro/sanny-crypto-ai-trader/pull/168) added per-window ingest outcomes. PR [#169](https://github.com/sannypro/sanny-crypto-ai-trader/pull/169) corrected the average records-per-envelope metric to retain fractional precision. All merged and deployed.

| UTC | Envelopes | Trade records | Queue wait avg / max | Processing avg | Accepted | Stale |
|---|---:|---:|---:|---:|---:|---:|
| 14:41:41 | 10 | 13 | 11.2 / 34.9 s | 4.58 s | 13 | 0 |
| 14:42:42 | 49 | 82 | 58.1 / 62.6 s | 0.86 s | 40 | 42 |
| 14:43:44 | 50 | 104 | 60.0 / 65.1 s | 0.91 s | 56 | 48 |

The trade freshness gate was evaluated at processing time. When queue residence approached the 60-second freshness threshold, 90 records were classified as stale across the latter two windows. Duplicate, future-timestamp, and out-of-order outcomes were zero. This demonstrated that internal queue residence could make fresh-at-receipt trades fail the existing age check.

## Stage 2.33 — Evaluate trade freshness at message receive time (implemented, merged, deployed; production acceptance complete)

PR [#170](https://github.com/sannypro/sanny-crypto-ai-trader/pull/170) merged as `d0261c079889271f6d838e1cb55e716c8d6139c7` and deployed as `dep-dcbcda92p2dc73aoi3lg` (Live). CI passed Ruff, pytest, and secret-history audit.

### Implementation

- Transaction freshness and future-timestamp checks use the original message `received_at_ms`, not the later worker processing time.
- The existing 60-second maximum trade age and 10-second future tolerance remain unchanged.
- The append-only repository fallback path uses the same receive-time reference.
- Tests cover a trade fresh at receipt but processed after more than 60 seconds, a trade stale at receipt, a future-dated trade at receipt, and the fallback repository path.

### Production acceptance (2026-12-07)

Instance `srv-dc992o7lk1mc73e6o2og-hrmcp` completed startup, connected Bitbank for 43 pairs, returned health HTTP 200, and remained in paper mode with live trading disabled.

| UTC | Envelopes | Trade records | Queue wait avg / max | Processing avg | Accepted | Stale | Queue end | Oldest pending |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| 14:49:32 | 16 | 29 | 17.2 / 33.6 s | 2.82 s | 29 | 0 | 21 | 38.9 s |
| 14:50:32 | 27 | 40 | 48.4 / 55.8 s | 1.89 s | 40 | 0 | 31 | 44.3 s |
| 14:51:36 | 27 | 44 | 63.3 / 73.4 s | 1.94 s | 44 | 0 | 38 | 73.6 s |
| 14:52:39 | 26 | 37 | 65.8 / 73.6 s | 2.10 s | 37 | 0 | 56 | 70.4 s |
| 14:53:40 | 31 | 76 | 91.1 / 105.9 s | 1.58 s | 76 | 0 | 57 | 103.2 s |

Across five consecutive windows, 226 trade records were accepted with zero stale, duplicate, future, out-of-order, invalid-envelope, or ingest-failure outcomes. Queue residence exceeded 60 seconds in four windows and reached 105.9 seconds maximum, yet fresh-at-receipt records were not falsely rejected. This validates the freshness-reference fix.

**Remaining issue:** the queue is still backlogged. Queue end depth rose from 21 to 57 and oldest pending age reached 103 seconds. The fix preserves valid trades; it does not increase consumer throughput. True ticker/transaction drops remained zero and the transaction queue stayed below its configured limit. No queue, pool, concurrency, or persistence setting changed.

## Stage 2.34 — Bounded multi-envelope transaction write (implemented, merged, deployed; production acceptance complete)

PR [#174](https://github.com/sannypro/sanny-crypto-ai-trader/pull/174) merged and deployed as Render deployment `dep-dcbckck9v7es738rokv0`. CI passed Ruff, pytest (466 tests), dashboard build, and secret-history audit. The implementation drains contiguous transaction envelopes in FIFO order up to the existing fairness budget of four, persists the grouped records in one repository batch, and retains each envelope's original receive timestamp. Per-pair monotonic ordering, event-ID deduplication, commit-after-persistence quality state, candle aggregation, bounded queues, and ticker fairness are covered by tests. No pool size, write concurrency, queue capacity, fairness limit, schema, or trading setting changed.

### Production acceptance (2026-12-07)

Replacement instance `srv-dc992o7lk1mc73e6o2og-qvr75` connected Bitbank for 43 pairs, returned health HTTP 200, and remained paper-only (`trading_mode=paper`, `live_trading_enabled=False`). Eight consecutive production windows:

| UTC snapshot | Transaction arrivals / envelopes processed | Batch count / avg envelopes per batch | Trade records accepted | Queue depth | Oldest pending age | Amortized processing per envelope |
|---|---:|---:|---:|---:|---:|---:|
| 15:03:54 | 107 / 28 | 8 / 3.50 | 61 | 79 | 38.5 s | 1.244 s |
| 15:04:55 | 46 / 64 | 16 / 4.00 | 185 | 61 | 75.4 s | 0.474 s |
| 15:05:55 | 53 / 52 | 13 / 4.00 | 96 | 62 | 74.3 s | 0.716 s |
| 15:06:55 | 33 / 52 | 13 / 4.00 | 117 | 43 | 74.8 s | 0.849 s |
| 15:07:56 | 41 / 48 | 12 / 4.00 | 88 | 36 | 46.3 s | 0.899 s |
| 15:08:58 | 49 / 52 | 13 / 4.00 | 100 | 33 | 44.1 s | 0.773 s |
| 15:09:58 | 36 / 56 | 14 / 4.00 | 159 | 13 | 14.3 s | 0.602 s |
| 15:10:59 | 60 / 48 | 12 / 4.00 | 86 | 25 | 23.2 s | 0.882 s |

Across the eight windows, 400 transaction envelopes carrying 892 trade records were processed in 101 repository batches (3.96 envelopes per batch on average), approximately 74.8% fewer transaction repository writes than one write per envelope. Weighted amortized processing time was approximately 765 ms per envelope, versus approximately 2.1 seconds in the pre-batch Stage 2.32 windows. After the initial startup burst, the transaction queue fell from 79 to 13 messages and oldest pending age fell from its ~75-second peak to 14.3 seconds. A later 60-message arrival burst temporarily raised the queue to 25; oldest pending age remained 23.2 seconds.

All 892 trade records were accepted. Duplicate, stale, future-timestamp, out-of-order, empty-envelope, invalid-envelope, and ingest-failure counts were zero. Stream reconnects and true ticker/transaction drops were zero. Ticker oldest-pending age stayed below approximately 5.1 seconds. Candle refresh completed all 43 configured pairs with zero request or ingest failures.

**Conclusion:** Stage 2.34 acceptance is complete. Bounded batching materially reduced repository writes and amortized per-envelope processing cost while preserving ticker fairness and data-quality behavior. The queue and oldest-message age recovered substantially; a short burst caused a bounded rise, without drops or ingest errors. No concurrency or pool tuning was needed.

**Next:** Stage 2.35 should verify steady-state queue recovery over additional windows without changing configuration. Keep the four-envelope cap and current fairness policy. If the queue or oldest age rises across consecutive windows, inspect batch duration and scheduled candle-refresh overlap before proposing another bounded adjustment. Keep `TRADING_MODE=paper` and `LIVE_TRADING_ENABLED=false`.



### Stage 2.35 — steady-state transaction queue recovery (implemented configuration retained; production acceptance complete)

The Stage 2.34 implementation was observed without code or configuration changes on the live Render instance `srv-dc992o7lk1mc73e6o2og-m2czr` (documentation deployment `dep-dcbcpjsipgvc73bf4rng`, Live). Twelve consecutive health windows were captured from 15:14:38 through 15:25:46 UTC on 2026-12-07. Bitbank stayed connected with zero reconnects.

| UTC | Transactions arrived / processed | Queue start → end | Queue high-water | Oldest pending transaction |
|---|---:|---:|---:|---:|
| 15:14:38 | 28 / 28 | 28 → 28 | 28 | 21.2 s |
| 15:15:38 | 60 / 60 | 28 → 3 | 29 | 5.2 s |
| 15:16:39 | 36 / 36 | 3 → 0 | 8 | 0 s |
| 15:17:39 | 36 / 36 | 0 → 6 | 7 | 5.3 s |
| 15:18:40 | 43 / 43 | 6 → 0 | 6 | 0 s |
| 15:19:41 | 31 / 31 | 0 → 0 | 7 | 0 s |
| 15:20:41 | 25 / 25 | 0 → 0 | 4 | 0 s |
| 15:21:42 | 22 / 22 | 0 → 14 | 14 | 8.3 s |
| 15:22:43 | 43 / 43 | 14 → 1 | 17 | 2.1 s |
| 15:23:45 | 26 / 26 | 1 → 5 | 5 | 7.7 s |
| 15:24:46 | 23 / 23 | 5 → 1 | 5 | 0.6 s |
| 15:25:46 | 23 / 23 | 1 → 4 | 4 | 1.7 s |

Across all 12 windows, every transaction arrival was processed in the same window (396/396). The queue briefly peaked at 29, was drained to zero, and finished at four pending messages; there was no sustained upward trend. Oldest pending transaction age peaked at 21.2 seconds in the first observed window and stayed below 8.3 seconds in the remaining windows. True transaction drops, true ticker drops, ingest failures, and reconnects were all zero. Ticker queue high-water remained at its 43-pair bound with coalescing and no true drops; its oldest pending age had one 40.7-second observation and one 16.6-second observation, then returned below 7.6 seconds in subsequent windows.

**Conclusion:** Stage 2.35 steady-state queue recovery acceptance passes for the observed interval. The bounded four-envelope batch and current fairness policy are retained; no queue, concurrency, pool, or persistence tuning is justified by these measurements. This is a finite production observation, not a guarantee against all future traffic patterns.

## Stage 2.36 — candle-refresh overlap and stream recovery observation (runtime-verified; 2026-12-07)

The same 12-window observation included both the regular 1-minute refresh and the 5-minute/15-minute refresh cadence, so the stream queue and batch timings could be compared during scheduled database writes.

- The 1-minute refresh continued to process all 43 pairs. Typical runs completed in 40.5–50.3 seconds; one early overlap window took 62.2 seconds. Every recorded request/ingest failure count was zero.
- The 5-minute/15-minute refresh completed 86 requests across 43 pairs in 59.7–64.6 seconds in the two observed runs, with zero request or ingest failures.
- During the later refresh overlap at 15:24:24–15:25:15, the transaction queue moved 5→1 and then 1→4; oldest pending age was 0.6–1.7 seconds. All 23 transaction envelopes were processed in each adjacent stream window.
- The early refresh overlap at 15:14:34–15:14:37 coincided with a 28-message transaction queue and 21.2-second oldest age. The next window processed 60 envelopes and reduced the queue from 28 to 3; the following window reduced it to zero. This was a recoverable burst, not persistent backlog.
- Transaction batch average duration across the windows varied with load (about 1.9–4.9 seconds per batch); no batch or ingest failures were recorded. During the later 1-minute and 5-minute/15-minute refreshes, average persistence was about 1.22–1.24 seconds and average market-write lock wait about 0.68–1.07 seconds.
- Health logs showed connected=True and reconnects=0 throughout. Paper mode remained active and live trading remained disabled.

**Conclusion:** The longer observation spanning both refresh cadences passed. Scheduled candle refreshes can briefly increase write-lock wait, but the transaction queue recovered and did not exhibit sustained growth; no true drops or ingest failures occurred. Do not change the batch cap, fairness, refresh cadence, pool settings, or write concurrency on this evidence alone.

**Next:** Stage 2.37 should establish a bounded read-path baseline for the database-backed dashboard, candle-history, and readiness queries: per-method sample count, duration average/max, returned-row count where bounded, and timeout/error counts. Drain metrics per health window, avoid SQL text or user data in logs, and do not alter query semantics or add redundant queries. This will distinguish read-side cost from the already-instrumented write path before any egress or index optimization. Keep `TRADING_MODE=paper` and `LIVE_TRADING_ENABLED=false`.


## Stage 2.37 — bounded database read-path diagnostics (implemented, merged, deployed; initial production baseline captured)

PR [#177](https://github.com/sannypro/sanny-crypto-ai-trader/pull/177) merged as `d3437fb08b6e5b8931a30899affac34f57d43eca` and deployed as Render deployment `dep-dcbd2grbc2fs73fjcsk0` (Live). CI passed Ruff, pytest (468 tests), dashboard Tailwind build, and secret-history audit.

The repository now records per-health-window sample count, average/max duration, returned-row totals, error counts, and timeout counts for the bounded read methods: `count_candle_events_by_utc_day`, `count_candle_events_for_range`, `get_candle_readiness_summary`, `list_events`, `list_candle_events`, and `get_persisted_candle_timestamps`. Metrics are drained with the existing processor health window and emitted as `Bitbank database read window`. No SQL text, parameters, credentials, or user data are logged. Query semantics, limits, statement timeouts, indexes, schema, pool settings, and trading behavior are unchanged.

### Deployment and production observations (2026-12-07)

Replacement instance `srv-dc992o7lk1mc73e6o2og-b7d97` completed startup, connected Bitbank for 43 pairs, returned health HTTP 200, and remained paper-only (`trading_mode=paper`, `live_trading_enabled=False`). Three consecutive read-metric windows:

| UTC | Readiness summary samples / avg / max | Readiness rows | Candle-history samples / avg / max | Candle-history rows | Read errors / timeouts |
|---|---:|---:|---:|---:|---:|
| 15:33:53 | 4 / 2,913 / 3,078 ms | 12 | 4 / 1,429 / 1,530 ms | 6,400 | 0 / 0 |
| 15:34:54 | 0 | 0 | 4 / 1,385 / 1,454 ms | 6,400 | 0 / 0 |
| 15:35:56 | 4 / 4,562 / 5,317 ms | 12 | 4 / 1,926 / 3,204 ms | 6,400 | 0 / 0 |

Other read methods had zero samples in these windows; their error and timeout counters also remained zero. The readiness query runs in the historical backfill scan, while candle-history reads were exercised by refresh/backfill consumers. The measured method duration includes connection checkout, statement execution, and row retrieval; it does not yet identify which subphase dominates. The readiness query average increased from 2.91 s to 4.56 s in the window that overlapped a backfill cycle and candle refresh. This is a correlation to investigate, not proof of a single cause.

The 15:35:56 stream window remained connected with zero reconnects, true ticker/transaction drops, and ingest failures. Transaction arrivals/processed were 52/52, but the queue moved from 5 to 32 pending messages and oldest pending age reached 21.0 seconds during a burst. This is bounded but warrants continued observation; do not infer that the queue recovered from this one window.

**Conclusion:** Stage 2.37's instrumentation and three-window read-path baseline are accepted. The first evidence points to readiness-summary reads (roughly 2.9–5.3 s) and 6,400-row candle-history reads (roughly 1.4–3.2 s) as the main measured read paths. There were no read errors or timeouts. No query, pool, concurrency, or write-policy changes were made.

**Next:** Stage 2.38 should split read duration into connection checkout, statement execution, and result materialization for the same bounded methods, preserving the current total-duration metric for comparison. This will determine whether slow readiness/candle-history reads are dominated by pool checkout or actual database work. In parallel, capture the next stream window to verify whether the 32-message transaction backlog drains. Do not change query semantics, pool settings, batch size, or concurrency until both the read subphase and queue-recovery evidence are available. Keep `TRADING_MODE=paper` and `LIVE_TRADING_ENABLED=false`.


## Stage 2.38 — read-query subphase timing and graceful stream shutdown drain (implemented, merged, deployed; production acceptance complete)

PR [#179](https://github.com/sannypro/sanny-crypto-ai-trader/pull/179) merged as `db0eb9c332f5efe5fafb9c795d92245a83e27f36`. CI passed Ruff, pytest (469 tests), Tailwind dashboard build, and secret-history audit. Render deployment `dep-dcbd9hbbc2fs73fjrc00` became Live.

Read-path total duration, rows, errors, and timeouts are retained. Each read method now additionally records connection acquire/release, statement-timeout setup, SQL execution, and result-materialization durations in the same bounded health window. The new measurements cover the same six methods as Stage 2.37. No SQL text, parameters, credentials, connection identifiers, or user data are logged.

The worker shutdown path was also hardened: on cancellation it finishes any already-dequeued batch, disconnects the stream producer, then drains queued events for up to 25 seconds before exiting. It logs drained and remaining counts when a queue is present. This is bounded and does not change normal runtime batching/fairness. A deterministic test verifies that a queued transaction batch is persisted before cancellation completes. On this rollout, the old instance's last queue snapshot was five messages and shutdown followed about 17 seconds later; no explicit drain-start log was emitted, so the final queue depth at cancellation is not independently known.

### Production read-phase acceptance (2026-12-07)

Replacement instance `srv-dc992o7lk1mc73e6o2og-6w44s` completed startup, connected Bitbank for 43 pairs, returned health HTTP 200, and remained paper-only (`trading_mode=paper`, `live_trading_enabled=False`). Four consecutive read windows:

| UTC | Readiness total avg | Checkout | Timeout setup | SQL execute | Materialize | Release |
|---|---:|---:|---:|---:|---:|---:|
| 15:48:42 | 3,164 ms | 614 ms | 468 ms | 1,927 ms | 0 ms | 153 ms |
| 15:49:43 | no readiness sample | — | — | — | — | — |
| 15:50:44 | 3,687 ms | 612 ms | 460 ms | 2,461 ms | 0 ms | 153 ms |
| 15:51:45 | no readiness sample | — | — | — | — | — |

Candle-history reads were sampled four times in every window:

| UTC | Total avg | Checkout | SQL execute | Materialize | Release | Rows |
|---|---:|---:|---:|---:|---:|---:|
| 15:48:42 | 1,530 ms | 611 ms | 745 ms | 9 ms | 153 ms | 6,400 |
| 15:49:43 | 1,448 ms | 600 ms | 579 ms | 3 ms | 150 ms | 6,400 |
| 15:50:44 | 1,485 ms | 612 ms | 705 ms | 2 ms | 153 ms | 6,400 |
| 15:51:45 | 1,529 ms | 608 ms | 621 ms | 3 ms | 151 ms | 6,400 |

All read error and timeout counters were zero. The readiness query's SQL execution (1.93–2.46 s) is the largest component; its separate statement-timeout setup round trip averaged 460–468 ms. Candle-history SQL execution averaged 579–745 ms; row materialization was negligible. Connection checkout stayed around 600–614 ms and release around 150 ms.

The stream recovered from the earlier Stage 2.37 backlog. Across the four windows, transaction queue depth moved 6→6, 6→1, 1→2, and 2→1; oldest pending transaction age was 12.4 s, 0.3 s, 0.3 s, and 1.9 s. Arrivals and processed envelopes matched in every window. Reconnects, true ticker/transaction drops, and ingest failures remained zero.

### Read-only Supabase query-plan audit

The connected Supabase project `zseotgdiktzgidbuncjt` reports approximately 921,066 estimated rows in `public.market_events`: 311 MB heap, 363 MB indexes, and 674 MB total relation size. The existing partial functional index `ix_market_events_pair_interval_closed_ts_v2` is 143 MB and has 12,480 recorded scans (24.6 million index tuples read). A read-only `EXPLAIN (FORMAT JSON)` of the readiness query selected this index for the pair/interval/time-range scan; no sequential scan or missing-index evidence was observed.

A cumulative `pg_stat_statements` snapshot for the readiness query showed 557 calls, mean execution 1,989.5 ms, max 5,192.1 ms, 323,123 shared blocks read, and zero temp blocks written. This corroborates the runtime SQL-execution timings; it is a cumulative snapshot, not a per-window measurement. No DDL, index creation, query rewrite, or database setting was applied.

**Conclusion:** Stage 2.38 read-subphase instrumentation and four-window production acceptance pass. The main measured readiness cost is SQL execution plus a separate timeout-setup round trip; candle-history reads are faster and result materialization is negligible. Existing index selection is already appropriate. The transaction backlog recovered to a small stable queue with no drops or failures.

## Stage 2.39 — Readiness timestamp parsing optimization and isolated benchmark (complete; 2026-12-07)

PR [#182](https://github.com/sannypro/sanny-crypto-ai-trader/pull/182) merged as `c6e06cca81f857c317c80a164250fae61626628f`. The readiness query uses indexed `event_timestamp_ms` as its canonical timestamp and retains payload integrity validation through exact text equality. Payload deduplication ordering, numeric/OHLC validation, closed-candle checks, gap checks, and the 15-second statement timeout remain unchanged. No schema/index/DDL, pool, concurrency, or timeout changes were made.

Production read-only validation sampled the newest 1,000 candle rows for each of 43 pairs (43,000 rows) and the full selected readiness input for BTC, ETH, and XRP across all three intervals (36,480 rows): zero invalid timestamp values, zero payload/column timestamp mismatches, and zero pair mismatches. A warm-cache BTC readiness `EXPLAIN ANALYZE` with identical parameters measured 1,486 ms for the original query and 802 ms for the candidate. Both used the existing partial functional index and wrote no temp blocks. This is a bounded query experiment, not a universal latency or egress-reduction guarantee.

Three independent isolated PostgreSQL 16 GitHub Actions benchmark runs compared regex/bigint timestamp parsing with indexed timestamp/text validation on 129,000 deterministic synthetic rows. All required exact result equivalence for the canonical fixture and passed. Seven-run median client-side results were:
- Run 1: 6.063 ms baseline vs 4.609 ms candidate (23.98% lower).
- Run 2: 6.351 ms vs 5.399 ms (14.99% lower).
- Run 3: 9.826 ms vs 7.779 ms (20.83% lower).

The synthetic fixture covers canonical positive-integer timestamp strings matching the indexed timestamp. It does not prove equivalence for malformed, non-canonical, negative, or leading-zero historical payloads. CI timings are comparative only and are not a Supabase production performance prediction. The benchmark used disposable PostgreSQL and synthetic data only; no Supabase development branch, production database connection/write, Render deployment, or trading configuration change was introduced.

**Conclusion:** Stage 2.39 code and bounded validation are complete. Keep `TRADING_MODE=paper` and `LIVE_TRADING_ENABLED=false`.

## Stage 3 — Initial dashboard/API read-path inventory (read-only; 2026-12-07)

A static source review of `src/sanny_crypto/static/paper_dashboard.html` and its API handlers found:
- The visible dashboard refreshes five resources in parallel every 30 seconds: activity, performance, portfolio, scheduler, and shadow trades.
- Polling pauses while the tab is hidden and refreshes immediately when visible again; preserve this behavior.
- Activity, shadow-trade, and portfolio reads are bounded. Market-wide readiness and Bitbank account assets are manual actions, not part of the periodic refresh.
- The dashboard uses same-origin credentials and `cache: no-store`; preserve authentication and private-data boundaries.

This source-level inventory does not establish actual production request counts, response bytes, cache hit rates, or Supabase egress contribution. A read-only Render log inspection found no existing per-request endpoint telemetry, so the runtime baseline cannot yet be quantified.

## Stage 3.1 — Privacy-safe dashboard refresh telemetry (implemented; isolated integration validation complete; production verification pending approval)

The isolated integration branch adds ASGI middleware for only five dashboard refresh endpoints: `/paper/activity`, `/paper/performance`, `/paper/portfolio`, `/paper/scheduler`, and `/paper/shadow-trades`. Each matched request logs a fixed endpoint label, HTTP status, elapsed milliseconds, and the sum of response-body chunks successfully passed through this middleware. If an unhandled exception escapes before `http.response.start`, the middleware logs fallback status 500 and zero bytes; the framework's outer error middleware may generate its error response outside this byte counter. Therefore this is middleware-observed body bytes, not a complete wire-byte measurement.

The middleware excludes query strings, headers, cookies, credentials, client IPs, response bodies, authentication endpoints, and unrelated API traffic. It adds no database queries, schema changes, external services, or persistent telemetry storage. It does not measure compressed wire bytes or Supabase egress.

Tests cover successful responses, error status, emitted body-byte counting, exclusion of auth/unrelated endpoints, exact path matching, and the configured API prefix. The initial functional revision `9f0389d86e69e26b7bd48dd19503dc469196f370` passed Ruff/pytest CI, dashboard build, GitGuardian, and reachable Git-history scan. Follow-up path/prefix hardening and workflow diagnostics are isolated in PR [#205](https://github.com/sannypro/sanny-crypto-ai-trader), open and draft. The latest integration head is `e5540694d877913f42dadaebb2f0801c1c121c70`, based on `main` at `a37442747eccd426694b3d5b5a12131a143066f3`; the exact latest head has successful push and pull-request CI, Tailwind build, and secret-history audit runs. The exact latest middleware revision now counts response status/body bytes only after the downstream ASGI server accepts each message; this avoids overstating bytes when a send fails. Regression tests cover downstream body-send rejection and aggregation of streamed response-body chunks. The original five focused telemetry tests passed in a disposable local harness (5 passed in 0.29 s); after adding streamed-chunk coverage, all six telemetry tests passed in a disposable isolated component harness (6 passed in 0.29 s). The harness was reconstructed from the fetched branch implementation and its six test cases; it is component-level validation, not repository-wide Ruff/pytest or dashboard-build validation. GitHub Actions runs on subsequent revisions repeatedly failed before job creation: CI run `47900813544`, Tailwind run `47900710285`, Secret Audit run `47900703365`, and PR CI/Tailwind runs `47901047802`/`47901041581` all ended in `startup_failure` with zero jobs. The relevant workflow registrations were fetched individually and are active: CI `439683886` (`.github/workflows/ci.yml`), Tailwind `443075578` (`.github/workflows/build-tailwind.yml`), and Secret Audit `442573182` (`.github/workflows/secret-history-audit.yml`). Failed run metadata points to those real workflow IDs and real file paths—not a synthetic `BuildFailed` workflow. The surfaced metadata does not expose the platform rejection reason.



**Minimal runner startup probe (2026-12-07):** Added a temporary, no-dependency workflow at `.github/workflows/stage-3-1-runner-probe.yml` on the isolated integration branch. It requests only one `ubuntu-latest` job and prints event/SHA metadata; it does not access secrets, external services, Supabase, Render, or trading functions. The workflow file is present and valid-looking in the branch. Immediately after commit `0b0b7e3643ebffee1857fdef41b4b5861e94e0cb`, exact-SHA push and pull-request workflow-run queries returned no runs, and the commit combined status had no status checks. This means the probe has not yet provided a runner-startup result; it must not be reported as passed or failed. Recheck the exact commit for a newly registered run before drawing conclusions. The probe is temporary and must be removed after diagnosis.

**Telemetry accounting hardening (2026-12-07):** The middleware now increments status/body-byte counters only after the downstream ASGI `send` call returns successfully. This ensures a rejected response-body send is not counted as emitted bytes. Added a focused regression test; the isolated five-test telemetry harness passes (5 passed in 0.29 seconds). This is not a substitute for full repository CI.

**Follow-up Actions isolation check (2026-12-07 19:39 UTC; superseded by the later probe check below):** The latest PR head is `50393af7c7fc8343b7d9ca2ab63737717fcc8af0`; explicit commit-run queries returned no `push` or `pull_request` workflow runs attached to that exact commit. The latest observed PR-event failures were CI run [47901047802](https://github.com/sannypro/sanny-crypto-ai-trader/actions/runs/47901047802) and Tailwind run [47901041581](https://github.com/sannypro/sanny-crypto-ai-trader/actions/runs/47901041581), both created at 19:32 UTC, both tied to their genuine active workflow IDs, and both with an empty jobs list. The latest push-side failures also have empty jobs lists; a later queued Tailwind push run [47900973412](https://github.com/sannypro/sanny-crypto-ai-trader/actions/runs/47900973412) likewise had no jobs when checked. No runner step or job log exists to inspect.

For comparison, the same repository's `main` branch CI run [47898769918](https://github.com/sannypro/sanny-crypto-ai-trader/actions/runs/47898769918) and Tailwind run [47898769726](https://github.com/sannypro/sanny-crypto-ai-trader/actions/runs/47898769726) both succeeded on commit `a37442747eccd426694b3d5b5a12131a143066f3` at 19:08 UTC. The isolated Stage 2.39 PostgreSQL benchmark also had successful runs on this repository earlier that day (for example [47875290520](https://github.com/sannypro/sanny-crypto-ai-trader/actions/runs/47875290520)). GitHub's public status page showed Actions operational and reported no incident on December 7 ([status](https://www.githubstatus.com/)). These comparisons show that the repository and workflows had recently executed successfully, but they do not prove the cause of the later Stage 3.1 startup failures or rule out a transient platform-side dispatch/runner issue. The PR's workflow-file changes only add branch-specific push triggers; the existing `pull_request` target remains `main`. Since all failed runs have zero jobs and no platform diagnostic message is exposed through the connected API, the root cause remains unverified and needs GitHub Support/platform-side investigation. Do not treat this as a code-level CI pass.
 Repository metadata reports the repository is public, enabled, and not archived. Actions administration/permissions and account billing state are not readable through the connected GitHub access, so those remain unverified. The latest docs-only commit has no CI or build run attached yet. Do not infer that local focused tests replace full CI. Keep Stage 3.1 pending full validation. Production measurement still requires a separately approved Render deployment and bounded observation window.

**Next:** validate Stage 3.1 against the current `main` tree, then obtain explicit approval before deployment. After deployment, measure per-endpoint request counts, status distribution, duration, and response bytes over a bounded observation window. Database-read timing and Supabase egress attribution remain separate evidence gaps; do not infer them from HTTP telemetry.



**Runner probe recheck (2026-12-07 19:44 UTC):** The PR head advanced to `e9cfdfd71791f7f85444e362750ee92bb3fe7627` (26 commits ahead, 0 behind `main`). Exact-SHA queries for both `push` and `pull_request` still returned no workflow runs, and the earlier startup-failure run `47901047802` still has an empty jobs list. The minimal probe therefore remains unexecuted; this is not evidence that a runner itself failed. The probe workflow is intentionally temporary and should be removed once the Actions dispatch issue is resolved. PR #205 remains open, draft, and unmerged.


**Telemetry review follow-up (2026-12-07):** Added a focused test to verify that multiple accepted ASGI response-body chunks are summed into the endpoint byte count, rather than recording only the first chunk. This additional test has been committed on the isolated PR branch; it has not yet run because the Actions dispatch/startup issue remains unresolved. Do not increase the reported passing-test count until it is executed.


**Isolated telemetry test result (2026-12-07 19:46 UTC):** Fetched the current `telemetry.py` and `test_dashboard_api_telemetry.py` from the integration branch, reconstructed the isolated middleware/test harness in a temporary directory, and ran it with the installed FastAPI/Starlette/pytest dependencies: **6 passed in 0.29 s**. This component-level rerun covers streamed chunk aggregation and downstream-send rejection, but does not execute the repository's complete dependency installation, Ruff, full pytest suite, dashboard build, or GitHub Actions workflows. Keep full CI pending.


**Exception-path regression test (2026-12-07):** Added a seventh focused test verifying that an exception raised by the endpoint before `http.response.start` is propagated unchanged while telemetry records the fallback status 500 and zero response bytes. A disposable subprocess-based pytest harness using a reconstructed copy of the current middleware and seven corresponding component scenarios passed **7 tests in 0.24 s**. This is a local isolated reproduction, not execution of the repository's exact test file or full project suite; Ruff, full pytest, dashboard build and GitHub Actions remain pending.


**Endpoint-coverage expansion (2026-12-07 19:49 UTC):** Added a parametrized regression test exercising all five configured dashboard refresh paths (`activity`, `performance`, `portfolio`, `scheduler`, and `shadow-trades`) through the ASGI middleware. This extends coverage beyond the two endpoints exercised by the FastAPI TestClient tests. The five new parameter cases have been committed but have **not yet been executed**; do not count them as passing. The existing seven isolated harness results above are unchanged and do not validate this new test code. Full project validation and Actions remain pending.


**Five-endpoint component check (2026-12-07 19:50 UTC):** Executed a disposable pytest subprocess containing a reconstructed copy of the current middleware and the new five-case endpoint-coverage test: **5 passed in 0.03 s**. This validates the five endpoint-label matching cases in isolation only. It is not execution of the exact repository test module, does not validate FastAPI application registration or the complete package, and does not replace Ruff, full pytest, dashboard build, or GitHub Actions. The exact PR head `34edd80569e27b9f8e855d6a1ca38f2847976659` still has no push-triggered workflow run; PR #205 remains Draft and unmerged.


**CI runner recovery and unrelated flaky-test diagnosis (2026-12-07 19:52 UTC):** A later Actions dispatch successfully started on an earlier integration-branch commit: the minimal runner probe passed and Tailwind build passed. CI installed the full development dependencies and Ruff passed, then pytest reported **481 passed, 4 skipped, 1 failed**. The failure was `tests/test_market_data_core.py::test_processor_orders_trades_then_creates_aggregated_candles`, not a telemetry test. Inspection found the test based its synthetic trades on arbitrary wall-clock milliseconds; those trades were not guaranteed to cross a 1-minute aggregation boundary, so the assertion that a completed candle exists could fail depending on the clock phase. Changed the test to use fixed timestamp `1_800_000_000_000`, exactly aligned to a 15-minute boundary, ensuring its three synthetic trades deterministically straddle the 1m, 5m and 15m buckets. This is a test-determinism correction only; production aggregation logic was not changed. The failing CI run was for commit `6127915c7b2df461cac3fcc1bc77263d7d7aaf05`, which differs from the then-current PR head; treat its result as diagnostic evidence, not a validation result for the current head. The deterministic-test fix is now committed as `72f90a2e00aa3411fe9a19895592cf76b1e6426e`; validation for this exact commit is pending.


**Full CI recovery validation (2026-12-07 19:54 UTC):** The integration branch CI run `47904764572` on commit `b4b5da1589bf1c16d7d547f51e5457a4f66e26de` completed successfully. `ruff check .` passed and the full repository suite reported **488 passed, 4 skipped in 20.76s**. The matching Tailwind build run `47904764484`, runner probe `47904764652`, and secret-history audit `47904764622` also succeeded. Important scope: this successful CI commit predates the subsequent deterministic timestamp test fix commit `72f90a2e00aa3411fe9a19895592cf76b1e6426e` and final roadmap commit `f511ddf07f60f1bd1ee6dd15ac89a1829a473120`. Therefore it validates the 488-test tree at `b4b5da1`, not yet the exact latest PR head; a fresh run for the latest head is still required before treating Stage 3.1 validation as complete.


**Deterministic market-data test correction and latest-head validation (2026-12-07 19:56 UTC):** The first fixed timestamp `1_800_000_000_000` was still in the future relative to the CI clock. The candle quality gate correctly rejected those generated candles as future-dated; the test therefore still failed. Replaced it with `1_700_000_100_000` (a past timestamp exactly aligned to 1-minute, 5-minute, and 15-minute boundaries). This keeps the test independent of wall-clock phase and avoids future-candle rejection. No production aggregation or quality-gate code was changed. On exact commit `33ad1909200a933eb0114752a4770686fbbd19df`, CI run `47905403571` completed successfully: Ruff passed and the full suite reported **488 passed, 4 skipped in 22.56s**. On the same commit, Tailwind build `47905403950`, secret-history audit `47905403819`, and runner startup probe `47905403582` all succeeded. This is the first full validation after the timestamp correction. PR #205 remains validation-only, Draft, and unmerged; no production deployment, Supabase changes, or live-trading changes.


**Temporary runner-probe cleanup (2026-12-07):** The isolated runner probe successfully started and completed on the telemetry integration branch (including run `47905624215` at the preceding validated source tree). Its diagnostic purpose is complete. Removed `.github/workflows/stage-3-1-runner-probe.yml` in commit `ff8b0f17b3cbaf3733c4fa026105b381a1d3f54b`; it is not intended to remain as a permanent workflow. This deletion does not change application code or telemetry behavior. Standard CI, Tailwind build, and secret-history audit remain enabled for the integration branch.


**Stage 3.1 integration-head validation completed (2026-12-07 20:00 UTC):** After removing the temporary runner probe and recording that cleanup, the exact integration branch head `e71699720733e620b16df2cf80f0675e3cee14c4` passed all standard GitHub Actions checks. Push-event CI run `47906033782` and PR-event CI run `47906044869` both succeeded; the CI job ran `ruff check .` successfully and the complete repository test suite reported **488 passed, 4 skipped in 21.42s**. Push and PR Tailwind build runs `47906033724` and `47906044876` succeeded. Push and PR secret-history audit runs `47906033814` and `47906044888` succeeded. The temporary runner-probe workflow has been removed; no production Render deploy, Supabase development branch, production database write, or live-trading configuration change was made. PR #205 remains open, Draft, validation-only, and unmerged. This validates the isolated integration branch only; it does not establish production telemetry behavior or measured Supabase egress.

---

## Current execution state and continuation plan (2026-12-08)

This status addendum supersedes earlier provisional status notes in this document where they still describe Stage 3.1/3.2 work as pending. The earlier entries remain as an audit trail of the investigation as it happened.

### Completed and in-flight stages

**Stage 3.1 — dashboard refresh telemetry: merged and deployed.** PR #205 was merged to main in commit 2aa04bcb5bd482410268e12a1af5a09720ec5537. The middleware records status, elapsed time, and accepted response-body bytes for the five dashboard refresh endpoints without recording credentials, request headers, query strings, response content, or client IPs. This is middleware-observed body size, not compressed wire bytes or direct Supabase egress.

**Stage 3.2 — dashboard read-path query reductions: merged and deployed.** The read-path changes in PRs #187–#195 were integrated and validated with the Stage 3.1 production release. The query-count evidence remains static source-level counting and test assertions; it is not a measurement of Supabase egress or end-to-end latency.

**Stage 3.3 — scheduler status payload reduction: merged and deployed.** PR #206 was squash-merged as 94742f6ac6162bd2fe603434ad443ec04414effa. The scheduler status now exposes the scalar last_auto_entry_model instead of embedding the large nested auto-entry cycle response. Render deployment dep-dcbi2mbbc2fs739ji2m0 reached live on the main paper-trader service. The pre-change scheduler response was observed at approximately 76 KB. A post-change authenticated dashboard refresh has not yet been observed in Render telemetry, so the actual byte reduction must remain unquantified until a real signed-in dashboard refresh is logged. Do not use an unauthenticated synthetic request to manufacture this sample.

**Stage 3.4 — activity/decision keyset pagination: merged and deployed.** PR [#207](https://github.com/sannypro/sanny-crypto-ai-trader/pull/207) was squash-merged to `main` with explicit user approval as `33741c26ebe7f2005bb91ce658f3c09ee4fa335c`. The activity endpoint supports deterministic (generated_at_ms DESC, audit_id DESC) keyset paging, with a 20-record dashboard page (maximum 100), paired cursor validation, `has_more`, and `next_cursor`. Older pages do not repeat all-history analytics queries. The dashboard retains full decision evidence, search, filters, sorting, expand/collapse, and a Load older decisions control; it appends unique audit records and rejects stale page responses after a refresh. The initial page keeps the analytics sample at 100 to preserve the previous dashboard sample depth. The old records remain reachable by paging; no history is discarded.

Exact-head validation recorded for the Stage 3.4 implementation: CI passed (Ruff; 492 passed, 4 skipped), Dashboard Tailwind build passed, Secret-history audit passed, GitGuardian passed, and Stage 3.2 PostgreSQL activity analytics, performance summary, and risk snapshot regression workflows passed. Render automatically deployed the exact merge commit as `dep-dcbj8vjtqb8s73d3soo0`, which reached `live`; startup completed and repeated `/api/v1/health` requests returned HTTP 200. This verifies deployment and health, not signed-in pagination behavior or measured production payload reduction. No Supabase development branch, production database write, or live-trading change was made.

### Remaining Stage 3 sequence

The following stages are ordered work packages, not claims of completion. Each one must be implemented and validated separately before the next begins.

1. **Stage 3.5 — compact decision summaries and detail-on-demand.** Keep enough indexed summary fields for the list, filtering, and counts; load the full AI/Python/execution evidence only when a user opens a decision. Preserve all existing evidence and authorization checks. Compare first-page and single-detail response sizes against the Stage 3.1 telemetry baseline.
2. **Stage 3.6 — refresh request deduplication and safe reuse.** Audit whether overlapping refreshes or repeated UI actions can share an in-flight request or reuse a bounded, short-lived result. Never share authenticated results across sessions or users; do not cache sensitive data in a public or cross-user cache.
3. **Stage 3.7 — conditional refresh for stable resources.** Add conditional reads only where the server can provide a reliable version/revision or last-updated marker. If no trustworthy version exists, retain the existing refresh behavior rather than infer freshness from client time.
4. **Stage 3.8 — payload and refresh regression budgets.** Add repeatable fixtures/tests for representative activity, decision-detail, scheduler, portfolio, and shadow responses. Track serialized bytes, request counts, and query counts separately; label synthetic measurements as synthetic.
5. **Stage 3.9 — Stage 3 acceptance and production observation.** Verify all dashboard features, authentication/privacy boundaries, mobile layout, hidden-tab behavior, and paper-only mode. Compare authenticated production endpoint logs over a bounded observation window. Do not equate body bytes with Supabase egress.

### Remaining Stage 4 sequence

1. **Stage 4.1 — market-data ingestion and storage audit.** Trace Bitbank source identifiers, event/candle deduplication, checkpoints, retries, write batches, and all historical-data readers. Record current continuity, coverage, and retention without changing production data.
2. **Stage 4.2 — incremental backfill and checkpoint correctness.** Build isolated tests proving that verified existing candles are skipped, missing ranges are filled, checkpoint recovery is idempotent, and retry/spacing fairness is preserved. Maintain the required closed 1m/5m/15m candle coverage, continuity, and freshness gates. No production Supabase backfill writes in the benchmark phase.
3. **Stage 4.3 — archive architecture and cost gate.** Identify which historical ranges are genuinely cold, which readers need them, and what must stay hot. Compare available private object-storage options, request costs, retention, and retrieval cost before choosing an archive. Do not assume an archive service or free tier is zero-cost.
4. **Stage 4.4 — isolated archive proof.** If Stage 4.3 finds a justified option and the cost is approved, prototype deterministic compressed Parquet partitions and a versioned manifest containing pair, timeframe, date range, row count, schema version, and checksums. Prove idempotent export, parity, and restore in an isolated environment before any production cutover.
5. **Stage 4.5 — unified hot/archive history access and acceptance.** Introduce one supported read boundary that can retrieve recent hot data and archived cold data transparently. Prove complete required historical coverage and parity through the supported path. Keep original production source rows intact through acceptance; source deletion/retention changes are a separate future approval, not part of this stage.

### Global execution guardrails

- Keep TRADING_MODE=paper and LIVE_TRADING_ENABLED=false.
- No Supabase development branch is to be created.
- Use disposable PostgreSQL and deterministic synthetic fixtures for isolated database benchmarks.
- Do not write to or backfill the production Supabase database as part of a benchmark or unapproved stage.
- Do not introduce schema/index changes merely to make a benchmark faster; first establish measured need and an approved migration path.
- Preserve authentication, private data boundaries, historical decision evidence, candle readiness requirements, and existing exchange request pacing.
- For every stage, report the exact commit/PR, tests and workflows, deployment state, and production observation separately. A green PR is not a production deployment; a live deployment is not proof of reduced egress.


---

## Stage 3.4 merge and production deployment verification (2026-12-07 22:36 UTC)

PR [#207](https://github.com/sannypro/sanny-crypto-ai-trader/pull/207) was squash-merged with explicit user approval as commit `33741c26ebe7f2005bb91ce658f3c09ee4fa335c`. Render service `srv-dc992o7lk1mc73e6o2og` automatically deployed that exact commit as deploy `dep-dcbj8vjtqb8s73d3soo0`; Render reported status `live` at 22:35:56 UTC. The build completed successfully. The new instance logged `Application startup complete`, Bitbank stream connection for 43 pairs, and repeated `GET /api/v1/health` responses with HTTP 200. The prior instance began graceful shutdown and logged a bounded stream queue drain with 41 pending events. This verifies deployment and health, not a signed-in dashboard's pagination behavior or a measured production payload reduction. No manual deploy was triggered because auto-deploy was enabled and the merge commit already initiated deployment.

## Stage 3.5 — compact decision summaries and detail-on-demand (started; design/audit only)

Implementation branch: `perf/stage-3-5-decision-detail`, based on the Stage 3.4 merge commit. Design note: `docs/STAGE_3_5_DECISION_DETAIL_DESIGN.md`.

Initial source audit confirms the current activity page selects and returns the complete audit rows, including verbose Gemini assessments, Python validations, rejection reasons, and execution/risk details. The dashboard immediately expands those payloads into coin-level decision cards, even when the user never opens a card. Stage 3.5 will retain the canonical full audit unchanged, return a compact summary projection for list/filter/count behavior, and load complete evidence from an authenticated detail endpoint on demand. Legacy rows must remain accessible without a bulk production backfill. The first implementation slice now adds an authenticated detail-read endpoint and a nullable, versioned compact-summary JSON column populated for new audits. SQLite migration is idempotent; PostgreSQL uses `ADD COLUMN IF NOT EXISTS`. Full-row activity responses are still unchanged while the dashboard migration is built. Exact-head CI passed Ruff, full pytest, Tailwind, secret-history audit, and three isolated PostgreSQL regression workflows. Stage 3.5 remains in progress.

Implementation progress (2026-12-07): the audit table now has a nullable `decision_summary_json` projection (version 1), populated for new audit rows. PostgreSQL uses `ADD COLUMN IF NOT EXISTS`; SQLite checks the existing table columns before adding the nullable JSON column. Paginated reads select only scalar list fields and the compact projection; legacy rows with a null projection are fetched individually for the current page and converted in memory without a bulk backfill. The authenticated detail endpoint remains the only path to full evidence. Dashboard decision cards now request complete evidence on first expansion, deduplicate in-flight requests per audit, cache details for the session, and clear the cache on logout. The existing list UI still receives compact AI/Python fields needed for filters and statuses.

Exact isolated validation passed for code commit `866716f8b3140b5630d80fdfadb9add304c31dd3`: GitHub Actions CI (Ruff and full pytest), Tailwind build, secret-history audit, PostgreSQL Activity Analytics, PostgreSQL Risk Snapshot, and PostgreSQL Performance Summary all completed successfully. The synthetic payload regression test confirms a compact list row serializes smaller than the full detail record; this is not a production egress measurement. PR #208 remains open and unmerged. No Render deployment, production migration/backfill, production benchmark write, or Supabase development branch was performed.

The isolated Stage 3.5 branch must preserve cursor pagination, first-page analytics, all decision evidence, authentication, private RLS/grant boundaries, and dashboard behavior. Any additive nullable schema migration must be idempotent and tested on disposable SQLite/PostgreSQL. No production database write, Supabase development branch, or Render deployment is permitted during isolated implementation/benchmark validation.

### Stage 3.6 — refresh request deduplication and session-safe reuse (implementation and automated validation complete; browser verification pending, 2026-12-08)

A follow-up branch based on the unmerged Stage 3.5 head introduces single-flight dashboard refreshes: concurrent manual, visibility, and polling triggers share one in-flight refresh promise rather than queueing a second full five-endpoint refresh. No response cache or cross-session reuse is introduced. A monotonically increasing dashboard-session generation invalidates results when logout occurs or a new login/recovery/restored session is established; stale refresh responses are discarded before rendering. Logout releases the refresh lock immediately, while an older in-flight request is prevented from clearing a newer session's lock. The work is isolated to dashboard UI behavior and regression assertions; no API, database, migration, scheduler, trading, or production changes are intended. Exact-head validation on commit `31c34a93dabed797955dcff0d8f75e85dc47ba57` passed GitHub Actions CI (Ruff + 499 pytest passed, 4 skipped), Tailwind dashboard build, and secret-history audit. A Node.js behavioral harness now exercises both single-flight coalescing (two overlapping triggers share exactly five endpoint requests) and session invalidation (old-session responses do not render or release a newer session's lock). This is deterministic JavaScript behavior testing, not a full browser/device integration test; browser-level/mobile verification remains pending. Because Stage 3.5 PR #208 is not yet merged, this Stage 3.6 branch is intentionally based on that PR head and must merge only after its dependency is integrated.


**Stage 3.6 exact-head validation update (2026-12-08):** The behavioral test harness was added in commit `31c34a93dabed797955dcff0d8f75e85dc47ba57`. It runs the actual `refreshDashboard` function extracted from the dashboard source in a Node.js VM with controlled pending requests. The single-flight scenario verifies overlapping triggers share the same Promise and issue exactly five endpoint requests; the stale-session scenario verifies old responses do not render and cannot clear the new session's lock. Exact-head CI passed (499 passed, 4 skipped), and Tailwind and secret-history workflows passed. The subsequent documentation-only head `6f84681ce77e0b4a0e34756d65c00bc8aa5493d3` also passed all three exact-head workflows: CI `47946408397`, Tailwind `47946408550`, and secret-history audit `47946408388`. This improves deterministic JavaScript behavior coverage but is not a real browser, mobile-device, or authenticated end-to-end test. Browser/mobile verification and dependency integration remain outstanding. PR #209 remains open and targets the unmerged Stage 3.5 PR #208 branch. No merge, Render deployment, Supabase branch/write, schema migration, or trading-mode change occurred.


---

## Stage 3.6 merge and deployment verification; Stage 3.7 conditional-refresh audit (2026-12-08 00:12 UTC)

**Stage 3.5 status correction:** PR #208 was squash-merged to `main` as `175c0159cf2c8cbcf3da324b6ee8236d13a806f1`; its Render deployment `dep-dcbkj1gn74is73cftpvg` reached `live`. The previous provisional paragraphs that describe PR #208 as unmerged are historical notes and are superseded by this status.

**Stage 3.6 — refresh single-flight and session invalidation: merged and deployed.** The original dependent PR #209 was closed unmerged because it was based on the pre-squash Stage 3.5 branch and was not a clean integration against current `main`. A clean branch based on Stage 3.5 merge commit `175c0159cf2c8cbcf3da324b6ee8236d13a806f1` was prepared as PR [#210](https://github.com/sannypro/sanny-crypto-ai-trader/pull/210), then squash-merged as `359cf67705b30318132ae34ec63842560a2baec4`. Exact-head CI, Ruff, full pytest, Tailwind build, and secret-history audit all passed. Render auto-deployment `dep-dcbklt15efls739ljef0` reached `live` at 2026-12-08 00:12:15 UTC. New instance `srv-dc992o7lk1mc73e6o2og-5922w` logged application startup complete, Bitbank stream connected for 43 pairs, repeated `/api/v1/health` HTTP 200, and startup configuration `trading_mode=paper`, `live_trading_enabled=False`. The prior instance shut down gracefully. Automated Node.js behavioral tests cover single-flight coalescing and stale-session invalidation. Authenticated real-browser/mobile verification remains pending; production request/egress reduction has not yet been measured. No Supabase development branch, production schema/data write, or live-trading change occurred.

**Stage 3.7 — conditional refresh for stable resources: completed as a no-change safety decision (audit only).** Reviewed the five authenticated dashboard refresh resources and their backing models/repositories:

- `/paper/activity`: `generated_at_ms` is assigned from request time, not a stable data revision; first-page analytics are also time-window-sensitive.
- `/paper/shadow-trades`: its generated timestamp is request time and analytics are calculated relative to the current time; outcomes can mature as future candle data becomes available.
- `/paper/performance`: unrealized valuation explicitly depends on fresh ticker marks and the report timestamp, so equal ledger state does not imply equal response content.
- `/paper/scheduler`: status combines changing lease expiry/ownership, scheduler runtime state, and job checkpoint fields; no single monotonic revision covers the complete representation.
- `/paper/portfolio`: the response combines account, open positions and controls, recent orders, fills, and ledger entries. Although constituent records have timestamps, the endpoint exposes no single transactionally consistent monotonic revision covering inserts, updates, removals, and all returned collections. Computing a validator by re-reading those tables would still perform the database work and would not safely avoid the source reads.

No endpoint currently exposes a trustworthy complete-resource version/ETag/Last-Modified token. A client-time heuristic or response-generation timestamp would risk returning stale portfolio, scheduler, analytics, or market-mark data. Adding a conditional request that still has to query the same database state would reduce only Render-to-browser response bytes, not establish a Supabase read/egress reduction. Therefore no conditional caching, 304 handling, or client-side stale reuse was added. Existing refresh behavior remains unchanged and fail-safe. Revisit only after a reliable database-backed revision/change-sequence is designed with complete mutation coverage and a way to validate it without repeating the expensive reads. This is an intentional Stage 3.7 no-op, not an omitted implementation.

Stage 3.7 made documentation-only changes. No application code, API behavior, schema, indexes, scheduler, trading logic, or production data changed. Stage 3.6 browser/mobile verification and Stage 3.8 regression-budget work remain outstanding.


---

## Stage 3.8/3.9 production observation and deployment verification (2026-12-08 00:19 UTC)

**Stage 3.8 — synthetic payload regression budgets: merged, but the first production observation exposed an important fixture limitation.** PR #212 was squash-merged as `b0dc9def27ed2354e65160070712db58edb96821`. Its deterministic synthetic payload fixtures and byte ceilings passed CI. These fixtures are explicitly synthetic and must not be treated as production payload baselines. A signed-in dashboard session subsequently generated the following Render middleware observations on the Stage 3.8 runtime (UTC 00:19:02–00:19:11):

| Endpoint/request | HTTP | Middleware response body | Duration |
|---|---:|---:|---:|
| `/paper/activity?limit=1` | 200 | 36,140 bytes | 7,818.72 ms |
| `/paper/scheduler` | 200 | 863 bytes | 3,658.81 ms |
| `/paper/portfolio?limit=20` | 200 | 776 bytes | 4,347.77 ms |
| `/paper/shadow-trades?limit=100` | 200 | 70,548 bytes | 7,083.91 ms |
| `/paper/performance` | 200 | 1,263 bytes | 8,914.63 ms |
| `/paper/activity?limit=20` | 200 | 367,009 bytes | 9,408.33 ms |

These are accepted response-body byte counts observed by the application middleware; they are not compressed wire bytes, browser transfer sizes, nor direct Supabase egress. The sample represents individual endpoint requests, not a complete refresh-cycle aggregate. The first-page activity response alone is much larger than the original synthetic 24 KB activity budget, and shadow-trades also exceeds its original 48 KB synthetic budget. This demonstrates that the synthetic fixtures are not yet representative of production data shape. Do not claim the Stage 3.8 budget is an enforced production ceiling. A follow-up fixture calibration must use sanitized structural shapes and representative size distributions without copying production records or sensitive evidence. The actual response size should be budgeted separately for the page limit, and the large activity fixed/analytics component should be profiled before setting a meaningful threshold.

**Stage 3.9 — merge, deployment, and initial real dashboard observation.** PR #213 adds a Node.js DOM-shim test that executes the actual dashboard visibility-polling source and verifies visible/hidden/disconnected transitions. Exact-head CI (Ruff + full pytest), Tailwind build/responsive utility verification, and secret-history audit all passed. PR #213 was squash-merged as `419ab7f317ad0c99140ad0fe94f66a518dd17d40`. Render auto-deploy `dep-dcbkpc68bjmc73ecg1r0` reached `live` at 2026-12-08 00:19:23 UTC. New instance `srv-dc992o7lk1mc73e6o2og-tgk7k` logged application startup complete, Bitbank stream connected for 43 pairs, repeated health HTTP 200, and startup configuration `trading_mode=paper`, `live_trading_enabled=False`. The previous instance shut down gracefully. The dashboard page and both CSS assets returned HTTP 200. The observed dashboard API requests above returned HTTP 200. This establishes one authenticated-dashboard refresh observation in the logs, but not full real-browser/mobile acceptance: no device viewport, touch interaction, login/logout boundary, hidden-tab timer behavior, or complete repeated refresh cycle was independently inspected in a browser automation session. The automated test covers the polling source in a deterministic DOM shim only.

**Next Stage 3.9 actions:** (1) calibrate synthetic byte fixtures using representative sanitized response structure and explicit per-resource page sizes; (2) observe at least one complete refresh cycle and a subsequent 30-second refresh in telemetry, counting all five refresh resources and summing response bytes; (3) obtain user confirmation of mobile layout and login/logout behavior, because no authenticated real-browser control is available in this run; (4) separately inspect query-count and database-read telemetry before making any Supabase egress claim. Stage 4.1 must not start until Stage 3.9 acceptance criteria are met or explicitly documented as blocked with the remaining user-side verification identified.

No schema changes, production data writes/backfills, Supabase development branch, or live-trading enablement occurred during these stages.


**Stage 3.8 calibration follow-up (2026-12-08 00:23 UTC):** PR [#215](https://github.com/sannypro/sanny-crypto-ai-trader/pull/215) was squash-merged as `65da9f696fd46a9a3a2226681599dbdaf3464970`. The activity fixture now represents the compact per-decision pair projection, compatibility AI/Python arrays, bounded rejection-reason duplication, and first-page analytics; it has separate limit=1 and limit=20 budgets. The shadow fixture now includes rejection reasons and all selected horizon-result fields. Updated synthetic ceilings are 50 KB for activity limit=1, 450 KB for activity limit=20, and 90 KB for 100 shadow rows; other resource budgets remain as previously defined. Exact-head CI (Ruff and pytest), Tailwind build, and secret-history audit all passed. Render auto-deployment `dep-dcbkrfvb9u1s73dquub0` reached `live`; new instance `srv-dc992o7lk1mc73e6o2og-rw5w8` logged application startup complete, Bitbank connected for 43 pairs, health HTTP 200, and `trading_mode=paper`, `live_trading_enabled=False`. This is test-only source change; the production deploy was triggered by repository auto-deploy. The fixture ceilings are guardrails around deterministic synthetic shapes, not production hard limits or evidence of reduced Supabase egress.

Stage 3.9 remains open for a second observed 30-second refresh cycle and user-side confirmation of mobile layout and login/logout behavior. No further stage should mark those acceptance criteria complete without evidence.

---

## Stage 4.1 — market-data ingestion, historical-reader, and retention audit (2026-12-08; read-only audit complete)

**Scope and safety:** inspected the current `main` implementation and relevant tests/docs for Bitbank normalization, REST/stream ingestion, candle aggregation/refresh, event persistence, resumable backfill, PostgreSQL readiness queries, backtest/selection, paper-runner readiness, and analysis/intelligence APIs. This was a code-and-test audit only. No production database query/write, backfill, schema/index change, deployment, Supabase development branch, or trading-mode change was performed.

### Ingestion and persistence findings

- Bitbank intraday candle dates are normalized to UTC calendar dates. Existing client and candle-refresh tests cover JST/UTC boundary behavior and the case where the current UTC date is not yet published. The refresh module's local-day wording is inconsistent with the UTC implementation; treat this as a documentation mismatch and do not change the behavior without a separately tested decision.
- Event IDs are deterministic SHA-256 identities over normalized event content. Trade transaction IDs are used where available. Candle identity includes timeframe and timestamp plus payload, so a revised candle at the same timestamp is a distinct event revision.
- `market_events.event_id` is the primary key; inserts use conflict-do-nothing semantics. Multi-row writes are bounded to 100 records per statement. The repository is append-only in the inspected implementation.
- PostgreSQL candle readers choose the latest revision per pair/timeframe/timestamp using received time and event ID as tie-breakers. Closed historical candles are admitted from `rest_historical` or explicitly closed stream aggregates. Exact timestamp verification, not a daily count alone, is the final backfill coverage check.
- The in-memory candle aggregator retains open buckets only in process memory and persists closed aggregates. It does not restore unfinished open buckets after restart. Recent REST refresh may restore recent closed candles, but exact trade-derived continuity across restart is not established by that fact alone; keep this as a continuity risk for isolated Stage 4.2 tests.
- Backfill task state is persisted per pair/date/timeframe. Claims use bounded retry/stale-running windows; never-attempted work is prioritized over retries; each cycle has a bounded task budget. Completed checkpoints are rechecked against exact persisted timestamps when coverage is missing.

### Historical readers and consumers

- `BacktestService` is the canonical bounded history path for backtest, walk-forward selection, and several paper-runner/readiness consumers. It reads closed 1m/5m/15m candles, deduplicates revisions, uses 1,000-row pages, caps lookback at 12,000 candles per timeframe, and has an 8-second process-local cache with in-flight coalescing.
- PostgreSQL readiness summaries inspect the required 1m/5m/15m coverage (selection currently requests 9,600 / 1,920 / 640 candles respectively), closed-state validity, OHLC integrity, timestamp continuity/gaps, and freshness without exporting all history rows.
- Market-wide readiness and backfill readiness use that summary when available, with bounded frame loading as fallback. Paper runner uses the same backtest service for historical frames and readiness gates.
- **Reader consistency gap to preserve for follow-up:** technical-analysis and market-intelligence services do not use the canonical `list_candle_events` path. They call generic `list_events(limit=1000)`, ordered by `received_at_ms`, then filter timeframe and deduplicate timestamps in application memory. This path does not apply the same closed-candle predicate before the 1,000-event limit and may spend its limit on revisions or other intervals. Do not assume these endpoints have identical history/closed-candle semantics to backtest or readiness. Stage 4.2/4.5 should add parity tests and resolve the shared read-boundary contract before any archive cutover; do not silently change endpoint behavior during this audit.
- Backtest documentation confirms historical news is not replayed because a complete timestamped news archive/source-availability timeline is unavailable. An archive of candles alone must not be represented as a complete replay of all historical decision inputs.

### Retention and archive findings

- The inspected `market_events` table definition has no time partitioning or database TTL. The inspected market-event repository exposes append/read operations and no retention/delete routine; the current migration inventory contains no market-event retention/partition cleanup migration.
- The roadmap's existing policy remains authoritative: retain source rows during Stage 4; archive before any later removal; require backup, verified archive parity, reader cutover, restore test, rollback readiness, and explicit approval before source deletion.
- No concrete hot-retention duration or cold-archive age threshold is currently justified by the code or tests. Do not invent a 7/30/90-day cutoff. Stage 4.3 must derive a threshold from actual active-reader lookback, required backtest/research history, measured storage/egress, archive cost, and restore requirements.
- Bitbank public API availability is not proof that arbitrary old trades/tickers can be reconstructed. Existing documentation supports historical candles and date-addressed transactions, but archive design must respect actual exchange endpoint availability and the absence of a complete historical news archive.

### Stage 4.1 exit decision

**Audit complete; no production changes.** The ingestion, persistence, checkpoint, primary candle-reader, dependent consumer, and retention-policy surfaces have been mapped sufficiently to start Stage 4.2 as an isolated correctness-test phase. Stage 4.2 must first cover restart continuity, exact timestamp/checkpoint idempotency, reader parity (especially analysis/intelligence versus backtest), revision selection, closed-candle eligibility, and retry fairness. Use disposable SQLite/PostgreSQL or deterministic synthetic fixtures only. No production Supabase backfill writes, schema changes, or archive provisioning are authorized by this audit. Stage 4.3 remains gated on measured retention needs and an approved cost comparison.


## Stage 4.2 — isolated candle-reader and checkpoint correctness (2026-12-08; in progress)

**Latest verified code commit:** `fb23536d9d170044db625fd04d42fea80726b0ce` on `test/stage-4-2-candle-reader-parity`. GitHub Actions run [#1389](https://github.com/sannypro/sanny-crypto-ai-trader/actions/runs/48006340714) passed the full suite (**521 passed, 5 skipped**, Ruff **All checks passed**) and PostgreSQL 16 integration (**1 passed, 23 deselected**). Follow-up CI run [#1390](https://github.com/sannypro/sanny-crypto-ai-trader/actions/runs/48006346020) also completed successfully: both the full `test` job and the disposable PostgreSQL 16 integration job passed. PR [#219](https://github.com/sannypro/sanny-crypto-ai-trader/pull/219) remains open and unmerged.

### Implemented and verified in isolated tests

- Technical-analysis and market-intelligence prefer the canonical `list_candle_events(pair, interval, limit=1000)` repository path. A compatibility fallback remains for legacy/lightweight integrations, but it calls `list_events(limit=1000)` with no offset/cursor pagination. That fallback is best-effort only: mixed intervals or revision-heavy histories can consume the 1,000-event window before enough target-interval candles are seen. Do not describe fallback results as complete or equivalent to the canonical reader.
- Both consumers reject explicitly open candles. A legacy row with no `is_closed` value is admitted only when its source is `rest_historical`, the timeframe is supported, and the candle interval has elapsed.
- Service-level revision tests use repositories that deliberately return uncollapsed revisions; Analysis and Intelligence each select the expected candle by `(received_at_ms, event_id)`. Intelligence's test captures the candles passed to its engine and verifies the selected latest close.
- Legacy-only repository tests demonstrate that 1,000 newer events from another timeframe can fill the compatibility fallback window.
- Regression fixtures verify that a later open aggregate revision cannot displace the latest eligible closed candle.
- A six-scenario readiness parity matrix compares summary-based and full-frame results for missing 1m coverage, 5m gaps, invalid 15m OHLC, stale latest 1m, future 5m close, and timeframe overlap.
- Boundary tests verify common timeframe overlap at 9,585 minutes passes while 9,584 fails, and 1m freshness at 300 seconds passes while 301 seconds is stale.
- Revision-heavy SQLite pagination covers 17 timestamps, multiple closed revisions and open snapshots, page size 3, and verifies no gaps/overlap and latest eligible revision selection.
- Backfill crash-recovery and partial-coverage tests verify that persisted timestamps are recognized after interruption and checkpoints complete only after exact requested coverage is present.
- A processor-restart test verifies durable trade-event duplicate suppression, while explicitly demonstrating that a new process starts with an empty in-memory open-candle aggregator. This does **not** prove open-bucket restoration or uninterrupted trade-derived candle continuity.

### PostgreSQL integration and index evidence

- The GitHub Actions workflow runs a disposable PostgreSQL 16 service. Its integration test inserts isolated fixture candles and exercises the actual PostgreSQL `DISTINCT ON` revision-selection query and timestamp keyset pagination, including closed/open revisions. The job passed in runs #1389 and #1390.
- The disposable PostgreSQL CI test is separate from the linked Supabase production read-only plan audit recorded below; CI integration alone is not production evidence.
- The checked-in interval-query migration and standalone closed-candle partial-index proposal are distinct artifacts. The linked primary Supabase database's deployed closed-candle index and bounded live `EXPLAIN (ANALYZE, BUFFERS)` plans were verified in the 2026-12-08 follow-up below; broader pair/timeframe workload performance remains unbenchmarked.

### Remaining Stage 4.2 exit work

- Keep the compatibility fallback's no-pagination/1,000-event limitation documented. Do not add an unbounded scan, silently increase the limit, or break legacy integrations without a deliberate follow-up decision.
- Open 1m/5m/15m aggregate buckets remain process-local. Raw trades are persisted before aggregation, but no bounded pair + event-time replay reader currently exists to rebuild open buckets after restart.
- A safe recovery design must replay a complete bounded window per pair, prove the window is not truncated (and fail closed if the cap is reached), rebuild 1m/5m/15m buckets in timestamp order, and avoid duplicating already-persisted closed candles. Do not restore from an arbitrary `list_events(limit=1000)` slice or persist every open snapshot as a workaround.
- Full production 1m/5m/15m coverage/freshness acceptance has not been established. Fixture parity and CI integration tests are not production acceptance evidence.
- No production Supabase backfill writes, schema/index changes, archive provisioning, or Render deployment are authorized in this isolated phase.

**Exit status: in progress.** Reader parity, checkpoint idempotency, disposable PostgreSQL integration, and a bounded production index/query-plan sample are covered. Restart continuity and full production coverage acceptance remain open. Stage 4.3 remains gated on measured retention needs and an approved cost comparison.


### Stage 4.2 follow-up — trade replay source completeness audit (2026-12-08)

A focused read-only review of `BitbankPublicClient.get_transactions`, `MarketDataProcessor`, and the event repository clarifies why open-bucket recovery must remain blocked until the source contract is proven:

- `get_transactions(pair, date)` makes one date-addressed REST request and parses the returned `transactions` array. Bitbank's official Japanese public API documentation describes the date-specified endpoint as returning all executions for that date; the English documentation describes it as transaction history for the date. The API shape exposes no page token, offset, cursor, or expected-count field. This is a documented source contract, but the client currently has no independent way to detect a truncated response or verify a complete day against an exchange-provided count.
- The processor persists each normalized trade with the exchange transaction ID incorporated into its deterministic event identity. The event table can therefore suppress duplicate replays, but it cannot by itself prove that a REST response contains every trade for a requested time window.
- The existing generic `list_events` reader is limited to 1,000 rows, ordered by receive time, and has no event-time keyset cursor. It is not a safe replay source for rebuilding aggregator state.
- Replaying only the current 15-minute wall-clock bucket would not restore an older still-open bucket after a long quiet period or delayed restart. Conversely, replaying a fixed recent window without proving completeness could silently omit trades and produce incorrect OHLCV.
- Rebuilding an aggregator from persisted trades also needs a concurrency boundary: live stream trades arriving during replay must not be lost, double-counted, or applied out of timestamp order.

**Decision:** no recovery implementation is enabled or merged in this follow-up. Bitbank's published Japanese API contract supports using a date-addressed daily response as the intended replay source, but before production use the client must impose a defensive maximum response size and fail closed if that cap is reached, validate every returned trade and the requested UTC date boundary, and document that truncation cannot be independently detected from a response count. A correct design also needs a bounded event-time keyset reader over persisted trades, a safe live-ingestion handoff, and tests for quiet-period restart, page-cap exhaustion, out-of-order arrival, and duplicate replay. If the exchange cannot provide or substantiate a complete replay window, the system must fail closed and use authoritative closed REST candles for history rather than fabricate trade-derived OHLCV continuity.

This audit is code-level evidence only; it does not establish Bitbank's server-side response completeness, production trade retention, or the presence of all expected transactions in the database. No application behavior, schema, indexes, production rows, backfill tasks, Render deployment, or trading mode changed.

### Stage 4.2 follow-up — aggregation concurrency boundary audit (2026-12-08)

A second read-only processor audit identified a concrete ordering gap that must be addressed before any restart replay is implemented:

- `ingest_transactions` and `ingest_transaction_events` acquire `_write_semaphore` while validating and persisting accepted trade events, and commit quality-gate state before releasing the lock.
- Both methods then iterate the accepted trades and call `CandleAggregator.add_trade` **after** the semaphore has been released. The compatibility `_ingest_trade` path similarly persists through `ingest_event` and aggregates afterward.
- Consequently, the semaphore serializes database writes and quality-gate mutation, but it does not serialize the corresponding aggregator mutations. Two concurrent ingestion batches can persist in one order and reach the in-memory aggregator in another order. The current FIFO grouping behavior preserves order inside one supplied batch, not across concurrent callers or a REST-replay/live-stream handoff.
- The aggregator ignores a trade whose bucket is older than the currently open bucket. If asynchronous batch completion reorders trades across bucket boundaries, a late-applied earlier trade can be skipped rather than incorporated into its original bucket. This is especially material for replay, delayed arrivals, and concurrent stream ingestion.

**Required design invariant before implementation:** for each pair, the accepted-trade persistence decision and the matching aggregator application must have a single explicit ordering boundary, and replay must establish a deterministic handoff point with live stream ingestion. The design must specify how it buffers or pauses live events during replay, how it orders by `(executed_at, transaction_id)`, how it handles trades arriving behind the replay watermark, and how it resumes without double-counting. A global lock may be considered only after measuring its effect on unrelated pairs and the shared database write path; do not assume the existing write semaphore already provides this guarantee.

**Required isolated regression coverage:** (1) two concurrent ingestion batches deliberately paused between persistence and aggregation, proving aggregation order is deterministic; (2) a replay/live overlap with trades on both sides of a candle boundary; (3) a late trade older than the current bucket, with an explicit policy rather than silent omission; (4) duplicate trade delivery across replay and stream handoff; and (5) cancellation or repository failure during the handoff. Tests must use disposable repositories and synthetic trades only.

**Decision:** no ingestion or aggregation code was changed in this audit. Do not add replay pagination or enable restart recovery until this ordering invariant and the source-completeness guard are designed together. No production database, schema, index, backfill, Render deployment, or live-trading state changed.


### Stage 4.2 follow-up — production ingestion call-graph audit (2026-12-08)

A read-only call-site review narrows the concurrency finding above and identifies the current production ordering boundary:

- `main.py` creates one shared `MarketDataProcessor` and starts one `BitbankStreamIngestor.run()` background task. That task has one consumer loop: it dequeues one event/batch, awaits `_process_event_batch_safely`, and only then dequeues the next. `_process_event_batch_safely` shields the already-dequeued batch to completion during cancellation. The production stream worker therefore does not currently dispatch multiple transaction batches concurrently from its own consumer loop.
- `BitbankPublicStream` stores transaction envelopes in a separate FIFO queue; `get_event_batch` drains only contiguous transaction envelopes, preserving their queue order and limiting a batch to the transaction burst budget. `ingest_transaction_events` preserves envelope order and sorts trades within each envelope by `(executed_at, transaction_id)`. This is the existing live-stream serialization mechanism; it is stronger than the global repository semaphore alone for this one consumer path.
- The transaction queue is bounded. When full, `_handle_message` removes the oldest queued transaction envelope before adding the new one, increments explicit dropped-transaction metrics, and does not silently preserve every trade. Queue overflow is therefore a known data-loss boundary, not a recoverable guarantee. Any future replay/reconciliation design must treat a nonzero transaction-drop counter as a continuity alarm and reconcile from an authoritative complete source.
- The recurring REST candle refresh fetches pairs concurrently but calls `processor.ingest_candles` for each completed pair batch from its single refresh worker. Historical backfill processes claimed tasks sequentially and calls `processor.ingest_candles`; these paths persist closed REST candles and do not call `CandleAggregator.add_trade`. They can contend for the processor's repository write semaphore, but they do not currently race the in-memory trade aggregator.
- The post-semaphore aggregation gap remains a real processor-level API hazard for concurrent direct callers, compatibility `_ingest_trade`, or a future replay/live handoff. The call-site audit does not demonstrate that the current single stream worker is concurrently applying its own batches. It also does not establish that future recovery can safely overlap the stream.

**Design decision refined:** do not add a per-pair lock or queue speculatively. The current live stream already has one FIFO consumer, while REST candle writers do not mutate the trade aggregator. A future replay feature should first define an explicit per-pair replay/live barrier (including queue overflow and reconnect/drop reconciliation) and then choose whether a per-pair actor/queue or lock is needed. Independently, either make the processor's aggregation ordering invariant safe for concurrent direct callers or constrain/document that API as single-consumer before exposing replay. Do not change current ingestion behavior in this documentation audit.

No application code, production data, schema/index, backfill state, Render deployment, or trading mode changed.

## Stage 4.2 follow-up — live PostgreSQL reader plan observation (2026-12-08)

Read-only inspection of the linked `sanny-crypto-ai-trader` Supabase primary database (PostgreSQL 17.12, ap-northeast-1) confirmed the production index `ix_market_events_pair_interval_closed_ts_v2` exists. Its definition matches the pair + JSON interval + descending event timestamp/revision key and the closed-candle partial predicate used by the canonical reader. The table's planner estimate was approximately 1,013,297 rows.

Ran bounded `EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON)` for the canonical `DISTINCT ON (event_timestamp_ms)` reader shape, pair `btc_jpy`, each timeframe, and `LIMIT 1000`:

| Interval | Actual rows returned | Index rows consumed | Execution time | Shared blocks hit/read |
| --- | ---: | ---: | ---: | ---: |
| 1min | 1,000 | 1,859 | 91.919 ms | 1,726 / 0 |
| 5min | 1,000 | 1,016 | 394.905 ms | 404 / 132 |
| 15min | 1,000 | 1,028 | 200.963 ms | 250 / 90 |

All three plans used `ix_market_events_pair_interval_closed_ts_v2` with pair and interval as index conditions, then `Unique` for timestamp revision selection and `Limit`. No explicit sort node or temporary blocks appeared. The 5min and 15min observations included shared-buffer reads; timings are single-run observations and should not be treated as stable latency SLOs. The 1min query was cache-hot (zero shared reads). This is actual linked production PostgreSQL evidence, unlike the disposable PostgreSQL CI test, but it is only one pair/timeframe/limit sample and not a full workload benchmark.

A separate bounded 100-row non-deduplicating query plan also used the same index and completed in 3.233 ms; it is diagnostic only and not a substitute for the canonical DISTINCT ON measurement.

No SQL writes, DDL, index changes, migrations, data changes, backfills, or Supabase branches were performed. The EXPLAIN ANALYZE statements were SELECT-only. No Render deployment or trading-mode change.
