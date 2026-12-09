# Stage 4.2 — Incremental backfill and checkpoint correctness

**Started:** 2026-12-08 UTC  
**Base:** `main` at `ecb60aa9d9523143e3bdbaf18ff346c021937ac4` (Stage 3.9 reconciliation merge)  
**Status:** isolated implementation and regression tests pass; production adoption and full Stage 4.2 acceptance remain pending.

## Scope and safety

This stage evaluates resumable historical candle backfill and persisted checkpoint correctness. Work is limited to repository inspection, deterministic fixtures, disposable SQLite/PostgreSQL tests, and documentation until a separately reviewed implementation is ready.

- No production Supabase writes, backfills, migrations, schema/index changes, deletes, or archive exports.
- No Supabase development branch and no R2/object-storage provisioning.
- No changes to exchange request pacing, scheduler cadence, strategy, paper ledger, risk controls, or order execution during the audit.
- Keep `TRADING_MODE=paper` and `LIVE_TRADING_ENABLED=false`.

## Current source behavior

The current task key is deterministic per normalized pair, UTC date, and timeframe: `candle-bf-<pair>-<YYYYMMDD>-<interval>`. The worker claims each task with retry/stale timeouts, validates the returned pair/timeframe/UTC-day and duplicate timestamps, ingests the response, and checks that the returned timestamps are persisted before marking a newly fetched task complete.

The completed-task preflight in `run_resumable_backfill_tasks()` currently checks persisted daily candle count. If a completed task has `persisted_count > 0` (or the count is unavailable), it is skipped. A positive count does not prove that the expected timestamp set is complete: a day with one missing candle and many remaining candles can be skipped indefinitely. The exact timestamp reader is used after a fresh fetch, but not to validate an existing completed checkpoint before the skip decision.

Existing tests cover:
- completed tasks with zero persisted rows being retried;
- newly fetched task responses being checked against exact persisted timestamps;
- task retry intervals, never-attempted-task priority, bounded task budgets, and aggregate coverage-query timeout fallback.

The inspected tests do not establish correct handling of a completed task with partial but nonzero persisted coverage. The current count-only preflight is therefore a correctness gap, not a verified completion guarantee.

## Design decision and implemented approach

Do not replace the count threshold with a guessed nominal daily candle count. Exchange listing start/end, maintenance, and unavailable historical dates can make a full nominal count incorrect.

The implementation now stores a versioned expected-set fingerprint in an additive `paper_backfill_checkpoints` table:
- expected candle count;
- SHA-256 digest of sorted, unique UTC millisecond timestamps;
- the exact expected timestamp list, allowing a bounded membership query without treating unrelated additional persisted candles as a mismatch;
- fingerprint version and task identity (the stable scheduler job key).

A completed task is skipped only when every stored expected timestamp is found in the persisted closed-candle/historical set and its count/digest recompute exactly. A mismatch triggers bounded source revalidation; ingestion remains idempotent and existing source rows are never deleted or rewritten. The expected timestamp list is stored as JSON so the verifier can check membership directly; this is intentionally more robust than comparing a digest of all persisted day rows, which could contain additional legitimate timestamps.

Legacy completed checkpoints without an expected-set fingerprint are unverified. They must not be silently upgraded to verified merely because their persisted row count is positive. Their one-time recovery behavior must account for Bitbank historical availability: an empty or unavailable response is not proof that the expected set was empty. Preserve existing rows and record a deferred/unverifiable state for explicit follow-up rather than falsely claiming full coverage.

The code adds `paper_backfill_checkpoints` to the paper repository metadata. Existing `initialize_metadata()` creates new metadata tables, enables RLS, and revokes public/anon/authenticated grants; SQLite tests create the same table in a disposable database. This is an additive production schema change on application startup if merged and deployed. It is not deployed or authorized for production yet; merge/deployment remains a separate explicit approval gate.

## Implemented verification design

The worker reads expected timestamp membership in bounded batches of at most three pairs. At the current nine-day, three-timeframe task horizon, this keeps the timestamp query below the 50,000-value guardrail while avoiding a per-completed-task round-trip. Extra persisted timestamps outside a task's expected list do not invalidate the checkpoint; every expected timestamp must be present.

The checkpoint write occurs only after the source response passes pair/timeframe/UTC-day/duplicate validation, ingestion runs, and exact persisted timestamp read-back confirms every expected timestamp. If the process fails after ingestion but before the checkpoint write, the task remains retryable; the next fetch is idempotent and can establish the fingerprint. A legacy task with no fingerprint is never skipped based on a positive row count.

## Regression matrix and remaining acceptance cases

1. **Verified complete checkpoint:** stored count and timestamp digest match the persisted closed-candle set; skip without exchange fetch or ingestion.
2. **Partial nonzero coverage:** one or more expected timestamps are absent although the count is positive; do not skip; fetch and ingest only missing timestamps.
3. **Wrong-set / same-count coverage:** persisted count matches but one timestamp differs; digest mismatch must prevent a false skip.
4. **Empty legacy checkpoint:** legacy completed task has zero rows; retry/recover without marking it complete.
5. **Legacy partial checkpoint:** legacy completed task has nonzero rows but no fingerprint; do not infer completeness from count alone.
6. **Crash after ingest, before checkpoint completion:** rerun is idempotent, detects the already-persisted expected set, and safely completes without duplicate source rows.
7. **Crash before ingest / after claim:** stale-running recovery remains bounded and retryable.
8. **Exchange maintenance / listing boundary / empty source response:** do not synthesize expected candles or treat an empty response as proof of complete coverage.
9. **Malformed source response:** wrong pair, timeframe, UTC-day boundary, duplicate timestamps, invalid timestamps, or quality rejection cannot produce a verified checkpoint.
10. **Retry fairness and pacing:** never-attempted work remains ahead of retries; retry cooldown, bounded tasks per cycle, and configured request spacing remain unchanged.\n\nThe first implementation slice now has explicit regression tests for an empty exchange response on a legacy completed task (it remains unverified, gets an `empty` state, and receives no checkpoint) and malformed responses with wrong timeframe, UTC-day overflow, duplicate timestamps, or invalid timestamps (none are ingested or checkpointed). A crash-after-claim/before-fetch simulation also confirms the task stays deferred before the five-minute stale timeout, then is reclaimed and completed after the timeout with a verified checkpoint. Existing regression coverage confirms never-attempted tasks are not starved by retries and the Bitbank public client retains its shared request-start pacing and reserved priority capacity. These tests exercise fail-closed behavior; they do not establish Bitbank's historical retention or maintenance schedule.


### Exchange availability and maintenance evidence boundary

The official [Bitbank Public API documentation](https://github.com/bitbankinc/bitbank-api-docs/blob/master/public-api.md) documents the candlestick endpoint's date format and response shape, but does not specify a historical-retention window, per-pair listing-start calendar, or a public candlestick maintenance-status contract. The official [pair catalogue](https://github.com/bitbankinc/bitbank-api-docs/blob/master/pairs.md) lists pair symbols, base/quote assets, and an order-suspended (delisted) flag; it does not provide listing-start dates or per-pair historical-candle availability. Its general API section describes 4XX responses and the generic `success: 0 / data.code: 10000` error payload for any endpoint; that code alone is not enough to classify a historical day as permanently unavailable versus a transient or endpoint-level failure. The catalogue is useful for current pair status, not for retroactively proving that a given pair/date should have candles. Therefore:
- Never synthesize a successful empty timestamp set from HTTP 404, code 10000, maintenance, timeout, or an empty response.
- Keep historical fetch failures retryable/visible as errors or empty outcomes; do not write a completion fingerprint.
- Do not infer a pair's historical listing boundary from its current catalogue membership.
- Before adding a terminal `not_available` state or suppressing retries, obtain a trustworthy pair-specific listing-start/retention source and explicit acceptance rules.
- Continue to preserve the existing shared REST request-start pacing, low-priority concurrency cap, retry backoff, and priority capacity for freshness-critical candles.

This is a conservative source-evidence limitation, not a claim that Bitbank has no retention or listing metadata elsewhere.

## Acceptance gates

- Tests use deterministic synthetic candles and disposable SQLite/PostgreSQL only.
- Fingerprint comparison is deterministic across process restarts and independent of input ordering.
- Timestamp identity uses normalized integer UTC milliseconds and unique sorted values.
- All three required timeframes remain governed by the existing selector readiness evaluator (9,600 1m / 1,920 5m / 640 15m, continuity, overlap, and freshness).
- Existing retry/fairness/budget tests continue to pass.
- No source-row deletion, archive cutover, production backfill, or live-trading change is part of Stage 4.2.

## Current conclusion

The isolated checkpoint-fingerprint implementation and regression tests are complete for this first slice. Exact-head CI/security/build and PostgreSQL snapshot workflows passed. The production adoption gate remains open because merging/deploying creates the additive checkpoint table at startup; no production schema change, backfill, or data mutation has occurred. Remaining Stage 4.2 acceptance work includes exchange availability/maintenance boundaries, malformed-response and crash-before-ingest coverage, retry pacing/fairness regression confirmation, and safe legacy checkpoint handling when historical source data is unavailable.


## Exact-head validation (2026-12-08 11:23 UTC)

Head commit: `5dbae2fac5353f65c236c4f7182eab5cec9cbf8a`.

- Ruff: passed.
- Pytest: **516 passed, 5 skipped**.
- Secret history audit: passed.
- Dashboard Tailwind build: passed.
- Stage 3.2 PostgreSQL Risk Snapshot: passed.
- Stage 3.2 PostgreSQL Performance Summary: passed.
- Stage 3.2 PostgreSQL Activity Analytics: passed.

The SQLite repository test exercises the actual bounded batched timestamp-membership SQL, including historical-source acceptance, closed stream-candle acceptance, open stream-candle exclusion, and pair/timeframe isolation. These checks validate the isolated implementation; they do not authorize deployment of the additive production table. The exact-head run is the current code validation; subsequent documentation-only commits may trigger a new CI run but do not change the tested implementation.


## Latest exact-head validation (2026-12-08 11:38 UTC)

Head commit: `5582caa5660a74a64e44b243826f3f66e3aaf888`.

- Ruff: passed.
- Pytest: **521 passed, 5 skipped**.
- Secret history audit: passed.
- Dashboard Tailwind build: passed.
- Stage 3.2 PostgreSQL Risk Snapshot, Performance Summary, and Activity Analytics: passed.

This adds five parameterized regression cases covering legacy empty-response handling and malformed historical responses. It does not change production adoption status: the additive checkpoint table remains unmerged and undeployed.


## Latest exact-head validation (2026-12-09 11:02 UTC)

Head commit: `3d70309b1b2adac88686da4d5876a31ee504aa03`.

- Ruff: passed.
- Pytest: **522 passed, 5 skipped**.
- Secret history audit: passed.
- Dashboard Tailwind build: passed.
- Stage 3.2 PostgreSQL Risk Snapshot, Performance Summary, and Activity Analytics: passed.

The added crash-recovery test simulates process loss immediately after a persistent scheduler claim and before the exchange fetch or candle ingest. It confirms that the task is not reclaimed prematurely and is recovered only after the configured stale timeout. No exchange requests or data writes occur in the premature-retry branch.


## Source-boundary audit (2026-12-09)

The official Public API documentation was reviewed for the date-keyed candlestick endpoint and error envelope. It documents valid date-key formats and response fields but does not establish the per-pair historical availability facts needed to mark a date permanently unavailable. Stage 4.2 therefore keeps ambiguous historical 404/code-10000 and empty-response cases unverified and retryable/visible; it does not promote them to successful checkpoints. No API behavior, request pacing, or production data was changed by this documentation audit.


## Latest exact code/test validation (2026-12-09)

Head commit: `3f518eb5d200ae7ad10be790d52d17cd58ad1a3b`.

- Ruff: passed.
- Pytest: **523 passed, 5 skipped**.
- Secret history audit: passed.
- Dashboard Tailwind build: passed.
- Stage 3.2 PostgreSQL Risk Snapshot, Performance Summary, and Activity Analytics: passed.

The additional regression test simulates an ambiguous Bitbank HTTP 404 / `success=0, data.code=10000` response for a historical task. The task is recorded as an error with no persisted candles or checkpoint, is deferred until the retry interval expires, and succeeds on a later retry. This deliberately avoids treating an undocumented pair/date availability boundary as a successful empty history result.


## Production-readiness review — schema lifecycle (2026-12-09)

The checkpoint table is declared in the paper repository's shared SQLAlchemy metadata. The existing `initialize_metadata()` path runs `metadata.create_all` within the caller's database transaction, then checks/enables RLS and checks/revokes grants for every declared PostgreSQL table. The new table is additive, has a primary key on `job_name`, and does not require altering or backfilling existing rows. Repeated initialization uses `CREATE TABLE IF NOT EXISTS` semantics and leaves saved checkpoint rows intact (covered by an SQLite restart/idempotency regression test). A PostgreSQL metadata test asserts the checkpoint table is included in the RLS/grant audit path. No public/anon/authenticated grants are intentionally added.

Operational implications:
- Application startup performs the additive table creation on the first successful initialization after merge; this is still a production DDL change and is not covered by the existing PR merge approval.
- The DDL and RLS/grant checks execute in the initialization transaction. A failed initialization should roll back the transaction; the new table remains absent until a later successful startup.
- Rollback of application code does not automatically drop the table. The safe rollback is to revert application code while retaining the unused additive table; do not drop it without a separately reviewed migration and backup/restore plan.
- No data backfill, delete, archive migration, or existing-table column alteration is needed for this checkpoint feature.
- This review is based on code paths and disposable test doubles/SQLite, not a live production PostgreSQL migration rehearsal. Before deployment, a separate staging rehearsal and explicit approval remain required.

## Latest exact-head validation (2026-12-09)

Head commit: `ce61b75330e6b44c6eb72c5a467127242552f295`.

- Ruff: passed.
- Pytest: **525 passed, 5 skipped**.
- Secret history audit: passed.
- Dashboard Tailwind build: passed.
- Stage 3.2 PostgreSQL Risk Snapshot, Performance Summary, and Activity Analytics: passed.

Added regression tests cover repeat initialization preserving a saved checkpoint and PostgreSQL metadata inclusion of the checkpoint table in the backend-only RLS/grant audit path.


## Disposable PostgreSQL 16 schema rehearsal (2026-12-09)

A dedicated GitHub Actions workflow now starts a fresh PostgreSQL 16 service and creates disposable `anon` and `authenticated` roles. The integration test runs the actual `initialize_metadata()` implementation against a probe table and verifies:
- table creation succeeds;
- PostgreSQL reports row-level security enabled;
- `anon` and `authenticated` cannot SELECT from the backend-only table;
- the PUBLIC ACL contains no SELECT grant;
- the owner retains its implicit owner access;
- a second independent initialization transaction preserves the previously inserted row.

The rehearsal now uses the actual `paper_backfill_checkpoints` SQLAlchemy table and the full paper metadata, rather than a synthetic probe table. It passed on PR code head `2f14b77c299ac0dd34c7bd0742d7e266a18d2fe4`. The checkpoint table is dropped and the disposable PostgreSQL service is destroyed at job completion. This is an isolated CI rehearsal only, not a Supabase staging or production migration.


Latest exact code/test validation: `2f14b77c299ac0dd34c7bd0742d7e266a18d2fe4` — CI **525 passed, 6 skipped**; the actual-table PostgreSQL 16 checkpoint schema rehearsal passed; secret audit, Tailwind build, and all three Stage 3.2 PostgreSQL workflows passed.


## Checkpoint storage growth and query-index review (2026-12-09)

A disposable PostgreSQL 16 benchmark inserted one representative day of completed checkpoints for the audited 43-pair universe and all three supported timeframes:
- 129 rows/day (43 pairs × 3 intervals);
- 78,432 expected timestamps/day (43 × (1,440 + 288 + 96));
- measured JSON timestamp payload: 312,524 bytes/day;
- measured total checkpoint-table relation growth, including index/TOAST effects: 442,368 bytes/day;
- linear projection: approximately 108.79 MiB/year of JSON values and 153.98 MiB/year of total relation growth.

These are controlled-fixture projections, not a production storage forecast. Actual values depend on the number of pairs/tasks completed, timestamp distribution, PostgreSQL version/compression, and table/index maintenance. At the same measured rate, a 30-day retention window would hold roughly 12.66 MiB of relation growth; 90 days roughly 37.98 MiB. Without retention, the table grows continuously (about 770 MiB over five years at this rate).

The current membership query filters by pair, event type, and event timestamp. The existing `ix_market_events_pair_type_timestamp_received` B-tree index begins with exactly those columns, so the main predicates have an existing index path; timeframe/source/closed-candle checks are residual filters against payload/source. No new production index is proposed from this code-only review. A representative PostgreSQL `EXPLAIN (ANALYZE, BUFFERS)` with production-scale market-event volume is still required before any index decision.

Retention proposal (not implemented): retain at least 30 days of checkpoint fingerprints, which exceeds the current fixed nine-day task lookback with a safety margin. The worker currently only constructs tasks inside that nine-day window; older checkpoint rows are not consulted by the normal worker. A cleanup job would delete old checkpoint rows, however, and therefore is intentionally not added without explicit approval of a retention/deletion policy. Until then, the implementation keeps all records and the measured growth estimate is documented for capacity planning.


## Scheduler recovery and retry-fairness audit (2026-12-09)

A source review of the current scheduler implementation confirms the following behavior for historical backfill tasks:

- Task identities are stable per normalized pair, UTC date, and timeframe. The current task horizon is nine days, with the three supported intervals interleaved per pair.
- Each run builds the bounded task list, reads scheduler states in one batch, verifies fingerprinted completed tasks in pair batches, and sorts remaining work so never-attempted tasks precede retries. Previously attempted retries are ordered oldest-started first, with original task order as a deterministic tie-breaker.
- The runner helper's default budget is 18 tasks per invocation; the deployed Supabase-cron endpoint was observed passing `max_tasks=12`, which is the production argument for runtime-capacity analysis. A task claim uses a 15-minute retry interval and a five-minute stale-running timeout. A running task is not reclaimed before the stale timeout; an interrupted task is eligible for recovery. Claim/update operations are guarded by a row lock and compare-and-set on the previous start timestamp.
- Empty responses are recorded as unsuccessful `empty` outcomes. Ambiguous HTTP 404 / application code 10000 responses remain errors; neither outcome receives a timestamp fingerprint. The task is eligible for a later retry rather than being certified as a complete empty day.
- A crash after ingestion but before checkpoint creation is safe for data idempotency: the task is retried after the claim/cooldown rules, the historical insert is repeatable, and a fingerprint is only saved after exact timestamp read-back. A crash after claim but before ingestion is recovered only after the stale timeout.
- The public client retains the shared request-start lock/0.30-second pacing, global in-flight bound, low-priority concurrency cap, retry backoff, and priority capacity for freshness-sensitive requests. No pacing or scheduler behavior was changed in this audit.

The repository search and inspected pair/ticker/candle models did not reveal a pair-specific listing-start timestamp, retention field, or authoritative historical-availability registry. This is a bounded codebase finding, not proof that no external Bitbank source exists. Therefore no permanent-unavailability classifier or retry suppression is justified yet.

### Remaining acceptance limitation

The retry ordering prevents a failing early task from consuming the budget ahead of never-attempted work within a given task list. However, the fixed nine-day rolling task horizon and the deployed endpoint's observed 12-task argument mean sustained backlog behavior must be measured against the actual active pair universe and five-minute run cadence before claiming every retry is eventually serviced. The runner helper's 18-task default is not the production endpoint budget. No scheduler policy change is made without a deterministic fairness test and separate review.

No production database was queried or changed as part of this audit. No exchange requests, production backfill, deletion, archive migration, deployment, or live-trading action was performed.


## Backfill throughput / rolling-horizon capacity check (2026-12-09; superseded by runtime observation below)

The initial calculation used the helper's 18-task default and an assumed hourly invocation. That is not the observed argument passed by the deployed Supabase-cron endpoint, so its 432-tasks/day capacity and 144-pair break-even figures must not be used as production throughput claims.

The corrected runtime observation is recorded in the **Rolling-horizon capacity check — corrected from production runtime logs** section of PR #224's review record: Render logs show accepted endpoint cycles at five-minute intervals from 20:30 through 21:00 UTC on 2026-12-08, each with `max_tasks=12`. This gives a theoretical ceiling of 3,456 task slots/day only if all 288 scheduled cycles run successfully. It is not a measured number of completed tasks or a service guarantee. In the sampled cycles, most had no pairs needing history; two cycles reported three or four pairs needing history but still recorded zero tasks attempted/completed/failed/deferred and skipped completed scheduler tasks.

The helper's 18-task default remains a code-level default, not the deployed endpoint budget. Do not infer endpoint throughput from it. For the 43-pair / three-timeframe universe, 129 is an upper-bound daily arrival estimate (43 × 3), while actual eligible pairs, task dates, scheduler state, missed cycles, source availability, and endpoint behavior determine real work. The sample demonstrates why scheduler-state and candle timestamp-set completeness must be measured separately.

**Remaining fairness acceptance:** observe a representative period using the deployed five-minute cadence and `max_tasks=12`; capture accepted/completed cycles, tasks attempted/completed/failed/deferred, unvisited eligible tasks, retry ages, and oldest pending task age. Verify that retries and newly eligible tasks make progress without changing scheduler policy. No scheduler cadence, budget, strategy, or production configuration was changed.


## Production scheduler-state snapshot (read-only, 2026-12-08 20:45 UTC)

A read-only aggregate query against the production Supabase `paper_scheduler_jobs` table was used to check the existing backfill scheduler state. No rows were modified.

- 1,488 historical `candle-bf-*` scheduler rows existed in total; all 1,488 had `last_state='completed'` at query time.
- Within the current nine-day task horizon (UTC task dates 2026-11-29 through 2026-12-07), there were exactly 1,161 rows across 43 distinct pairs (43 × 9 × 3), all 1,161 in completed state.
- The aggregate found zero retryable (error/partial/empty), running, interrupted, or never-run backfill rows in the current horizon.
- Another 327 completed scheduler rows predated the current rolling horizon. These are existing scheduler-job records, not proof that the new fingerprint checkpoint table exists or that every old task would pass the new exact timestamp-set verification.
- The most recent persisted `autonomous-paper-entry` scheduler row was `no_trade`, completed at 2026-12-08 20:46:41 UTC. That status is not a backfill failure; it only records the paper-entry cycle outcome.

This snapshot supports that the current production scheduler had no recorded unfinished backfill jobs at that instant and that the observed rolling horizon matched the 43-pair census. It is a point-in-time scheduler-state observation, not a durable guarantee of future arrivals, a candle-level completeness audit, or validation of the not-yet-deployed Stage 4.2 fingerprint implementation. The new checkpoint table remains unmerged/uncreated in production. No production schema, candle data, paper ledger, or scheduler state was changed.


## Production planner-only query check (read-only, 2026-12-08 20:47 UTC)

A production `EXPLAIN (COSTS, VERBOSE, SETTINGS)` (without `ANALYZE`) was run for the exact bounded checkpoint-membership query shape: three pair keys, candle event type, three timeframe values, a small timestamp membership list, and the historical-source / closed-candle predicate.

PostgreSQL selected `Index Scan using ix_market_events_pair_type_timestamp_received`. Its index condition used pair, event_type, and event_timestamp_ms; interval and source/closed checks remained residual payload/source filters, as expected from the schema. The estimated plan cost was 0.43..26.22 with five estimated rows for this deliberately small literal sample.

This confirms the existing composite index is recognized by the production planner for the main membership predicates. It does not measure actual execution time, buffer reads, 50,000-value worst-case batches, or production-scale row counts because `ANALYZE` was intentionally not used. Do not infer a measured latency or prove no future index benefit from this planner-only check. A controlled staging/representative-volume `EXPLAIN (ANALYZE, BUFFERS)` remains the proper next performance test before any index change.

No production data was modified; no index or schema change was made.


## Production backfill triage and readiness fixes — 2026-12-09

**Correction to the first replay:** the initial exploratory query constrained event timestamps but did not constrain `received_at_ms`. It therefore included candles ingested after the historical readiness query had run and was not a valid reconstruction of that query's database snapshot. The resulting claim that the 20:50/20:55 flags were caused by the open-row/LIMIT ordering was too strong and is withdrawn.

A corrected read-only replay used each pair's actual readiness-query completion time as the `received_at_ms` cutoff, together with the cycle's fixed `now_ms`. Across the 20:50, 21:20, and 21:50 UTC cycles (12 flagged pairs), the original query returned 35/36 full timeframe counts; only the 20:50 `sol_jpy` 1-minute result was 9,599. That row was traced to an unclosed `rest_historical` candle at 20:50 received at 20:50:12.316 UTC—after the cycle's fixed `now_ms` of 20:50:01.404, but before the readiness SQL completed at 20:50:13.627. It consumed the LATERAL `LIMIT` slot and was then rejected as unclosed. Replaying the same snapshot with the new closed-candle predicate before `LIMIT` returned all 9,600 1-minute candles for `sol_jpy`. Thus all 36/36 pair/timeframe counts meet their requirements after the SQL fix; all large-gap and OHLC-invalid counts are zero. The common overlap remains **9,580–9,582 minutes**, just below the required **9,585 minutes**, while the latest common close is consistently **20 minutes old**.

This indicates a recent trailing-edge freshness delay (the 15-minute timeframe was one candle behind), not a demonstrated missing old-day history range. The scheduler nevertheless reported `pairs_needing_history` and skipped 108 completed tasks for each four-pair cycle. Source review confirms `build_backfill_tasks()` deliberately generates dates from `today - lookback_days` through yesterday and excludes the current UTC day. Therefore those completed previous-day tasks cannot repair a current-day trailing-edge delay.

A separate readiness-classification correction is now included in PR #224. When common overlap is short specifically because the common trailing close is 15–30 minutes old and timeframe start skew is at most 30 minutes, readiness adds `latest_common_timeframe_close_is_stale`. The result remains `stale_data` and ineligible for trading, but the overlap-only blocker no longer triggers old-day historical backfill. Independent insufficient-count, gap, and OHLC blockers still require backfill. Unit tests cover both the recent trailing-edge case and a genuine start-of-history shortfall.

The SQL change that moves closed-candle eligibility before the LATERAL `LIMIT` is now supported by the exact `sol_jpy` replay above: it fixes the one-count shortfall caused by a REST candle arriving during the sequential readiness scan. It does not resolve the separate 20-minute trailing-edge delay that keeps common overlap below threshold for all flagged batches. Its dedicated disposable-PostgreSQL regression passes.

No production data, schema, scheduler state, or runtime configuration was changed. Both fixes remain unmerged and undeployed pending exact-head CI/review and separate explicit approval.


## Production checkpoint membership query execution check — 2026-12-09

A bounded, read-only production `EXPLAIN (ANALYZE, BUFFERS, SETTINGS)` exercised three pairs, all three candle intervals, and a synthetic 50,000-value timestamp array equivalent to the checkpoint membership filter. PostgreSQL used `Index Scan using ix_market_events_pair_type_timestamp_received`; index conditions covered pair, event type, and timestamp, while interval/source/closed-candle predicates remained residual filters. The plan returned 70,576 rows in **5.306 seconds**, with 34,709 shared-buffer hits, 269 reads, and 110 temporary blocks read/written. Planner estimate was 12 rows versus 70,576 actual (large cardinality underestimation). This is a bounded shape rehearsal using `ANY(array)` rather than the exact SQLAlchemy-expanded `IN` bind list; it supports the existing-index choice but does not replace monitoring of real application timings or exact-driver plan capture.

The checkpoint timestamp-membership reader now applies the existing **15-second local PostgreSQL statement timeout** before executing its bounded query. This is above the measured 5.3-second rehearsal while preventing an unusually slow 50,000-value batch from holding a connection indefinitely. A capture regression test verifies the timeout is applied; SQLite remains unaffected. No production rows or schema were changed by the read-only plan check.


## Future and still-open candle exclusion — 2026-12-09

The PostgreSQL readiness summary now requires every selected candle's interval end to be at or before the fixed readiness snapshot (`event_timestamp_ms <= now_ms - interval_ms`) before it can consume a LATERAL `LIMIT` slot. The post-selection classifier applies the same boundary. A contradictory `is_closed=true` flag therefore cannot admit a future-dated candle or a candle whose interval has not yet ended. Historical REST candles without an explicit closure flag remain eligible only after the same interval-end boundary; explicit `is_closed=false` remains rejected.

The disposable PostgreSQL regression now inserts a future-dated historical candle marked `is_closed=true` alongside the normal open candle and verifies that neither displaces the two latest genuinely closed candles for each timeframe. Exact code head `0e10b2e4c54391b3bd5d253c98ebae43bcd9c361` passed Ruff and **530 tests, 8 skipped**; the actual-table Stage 4.2 PostgreSQL rehearsal, Secret history audit, dashboard Tailwind build, and all three Stage 3.2 PostgreSQL workflows also passed. The follow-up documentation-only commit is not a code change. No production schema/data/scheduler changes, merge, or deployment occurred.


## Runtime-argument correction and evidence boundary (2026-12-09)

The deployed backfill endpoint's observed `max_tasks=12` argument supersedes the helper default of 18 for production-capacity analysis. The five-minute cron schedule yields at most 288 invocation opportunities/day, but schedule opportunities are not successful task executions. The observed sample included cycles with zero tasks attempted even when readiness reported pairs needing history, because scheduler rows were skipped as completed. Those logs do not prove the exact missing timestamp sets; they motivate the fingerprint-based verification and continued read-only fairness observation.

Do not mark retry fairness complete from static ordering tests or theoretical slot arithmetic alone. The remaining evidence must correlate, over a representative rolling-horizon window, each accepted endpoint invocation with task-level attempted/completed/failed/deferred/skipped counts and oldest pending age. Any scheduler-budget or cadence change remains out of scope until that evidence and a separately reviewed deterministic fairness test justify it.

## Additional deployed fairness observation — 2026-12-08 22:35–22:55 UTC

A read-only Render application-log review of the deployed service recorded five accepted Supabase-cron cycles at 22:35, 22:40, 22:45, 22:50, and 22:55 UTC. Every accepted request used `max_tasks=12` and returned HTTP 202. Each readiness scan covered a four-pair batch from the 43-pair history universe; no readiness-query failures were logged.

| Cycle UTC | Pairs needing history | Tasks attempted | Completed | Failed/deferred | Skipped completed |
|---|---:|---:|---:|---:|---:|
| 22:35 | 0 | 0 | 0 | 0 | 0 |
| 22:40 | 0 | 0 | 0 | 0 | 0 |
| 22:45 | 0 | 0 | 0 | 0 | 0 |
| 22:50 | 4 | 0 | 0 | 0 | 108 |
| 22:55 | 0 | 0 | 0 | 0 | 0 |

At 22:50 the four flagged pairs were `arb_jpy`, `astr_jpy`, `atom_jpy`, and `avax_jpy`; the cycle skipped 108 scheduler tasks already marked completed. The immediately following 22:55 readiness batch found no pairs needing history. This short sample confirms the deployed argument and shows that readiness flags can coexist with completed-task skips, but it does **not** establish the missing timestamp sets, persistent backlog, starvation, or a need to change scheduler policy. It also does not validate the unmerged fingerprint implementation, which is not deployed.

**Fairness conclusion remains open:** this five-cycle sample is too short and has no task-level oldest-pending-age evidence. Continue read-only observations across a longer window, correlating each cycle's readiness candidates with exact task identities, attempts, completions, retries, and oldest pending age. Do not modify production scheduler state or configuration to manufacture a test. No production data/schema/runtime changes occurred during this log review.


## Extended deployed fairness observation — 2026-12-08 22:15–22:55 UTC

A further read-only Render log pass expanded the contiguous observation to nine accepted five-minute Supabase-cron cycles. Every request returned HTTP 202 with `max_tasks=12`; every readiness scan examined four pairs from the 43-pair history universe, and no readiness-query failures or unfinished-task recoveries were logged.

| Cycle UTC | Readiness batch | Pairs needing history | Tasks attempted | Completed | Failed/deferred | Skipped completed |
|---|---|---:|---:|---:|---:|---:|
| 22:15 | eth, flr, gala, grt | 0 | 0 | 0 | 0 | 0 |
| 22:20 | imx, klay, link, lpt | 4 | 0 | 0 | 0 | 108 |
| 22:25 | ltc, mana, mask, mona | 0 | 0 | 0 | 0 | 0 |
| 22:30 | oas, omg, op, pol | 0 | 0 | 0 | 0 | 0 |
| 22:35 | qtum, render, sand, sky | 0 | 0 | 0 | 0 | 0 |
| 22:40 | sol, sui, trx, xlm | 0 | 0 | 0 | 0 | 0 |
| 22:45 | xrp, xym, ada, ape | 0 | 0 | 0 | 0 | 0 |
| 22:50 | arb, astr, atom, avax | 4 | 0 | 0 | 0 | 108 |
| 22:55 | axs, bat, bcc, bnb | 0 | 0 | 0 | 0 | 0 |

The two readiness-positive batches therefore coexisted with 108 completed-task skips each, while the other seven batches had no readiness candidates. This is consistent with the previously documented trailing-edge freshness classification issue; it is not evidence that the named pairs have missing old-day timestamps. The 22:20 pair set was `imx_jpy`, `klay_jpy`, `link_jpy`, and `lpt_jpy`; the 22:50 pair set was `arb_jpy`, `astr_jpy`, `atom_jpy`, and `avax_jpy`.

This nine-cycle window extends (and overlaps) the previously documented 22:35–22:55 five-cycle sample; it is not an independent sample. It still does **not** establish persistent backlog, starvation, or timestamp-set completeness. The log format does not expose task-level oldest-pending age or exact task identity for the skipped rows. The fingerprint implementation is unmerged and undeployed, so these observations describe the pre-Stage-4.2 production behavior only.

**Fairness conclusion remains open:** continue read-only observation until task-level age and exact task-identity evidence can be correlated across readiness candidates, scheduler claims, retries, and completions. Do not change scheduler budget, cadence, or production state to manufacture evidence. No production data, schema, scheduler state, or runtime configuration was changed during this review.


## Supabase cron status and production-change boundary — 2026-12-08 23:09 UTC

A read-only query against the trader's Supabase project found historical-backfill pg_cron job `jobid=1` still configured for `*/5 * * * *`, but its current `active` flag is **false**. The latest `cron.job_run_details` entry is run 763 at 23:05:00 UTC, succeeded. This explains why the read-only Render log sample has no later five-minute backfill cycles; the service startup also confirms its local backfill loop is disabled and the worker waits for verified external triggers. No later run is visible in the queried run history.

The database log stream contains a 23:05:14 UTC multi-statement transaction that attempted to deactivate job 1 and truncate market-data/audit tables. Its first statement (`UPDATE cron.job`) failed with SQLSTATE `42501` (`permission denied for table job`). Because it was inside an explicit transaction, that error aborts the transaction; the subsequent TRUNCATE statements did not execute in that transaction. A separate read-only count at 23:09:58 UTC found 3,454 rows still in `public.market_events`. The current counts for `news_articles`, `paper_shadow_trade_outcomes`, and `paper_entry_decision_audits` were zero, but no baseline is available to attribute those counts to that failed transaction. The source of the current `active=false` flag is unresolved; the failed UPDATE is not evidence that it changed the flag.

Separately, Render event history shows a successful deployment at 23:07:04 UTC from commit `563465595a132f02c92abf9eaeafb29dd9e4ea18`, which removes the periodic schedule trigger from the GitHub Actions `crypto-paper-scheduler` workflow while retaining manual `workflow_dispatch`. That is the paper-cycle workflow, not the Supabase pg_cron backfill job; do not conflate their controls. This deployment was not triggered by PR #224.

**Operational boundary:** do not re-enable pg_cron job 1, re-add the GitHub paper-scheduler cadence, or retry any TRUNCATE/cleanup from this audit. The cron enablement and any production data cleanup require explicit separate approval. Fairness runtime observation is now blocked by the inactive Supabase cron; continue with isolated deterministic fairness tests and source review until the production trigger is separately authorized. No production data, schema, scheduler state, or runtime configuration was changed by this audit.


## Isolated fairness and combined-overlap regression — 2026-12-08 23:46 UTC

- The deterministic rolling-universe test now models the observed deployed five-minute invocation cadence, not a 15-minute interval: 43 pairs × 3 intervals = 129 tasks, `max_tasks=12`, one transient failure, and the existing 15-minute retry cooldown. Never-attempted tasks retain priority; the failed task is retried in cycle 11 after the 129-task universe has been serviced. All 129 tasks complete in the model, with no retry starvation. This is an isolated deterministic model, not production runtime fairness evidence.
- A source review found that the stale trailing-edge classifier could suppress a common-overlap blocker even when the latest timeframe start left insufficient history. The classifier now labels the overlap as freshness-only only if `now_ms - max(start_times)` still covers at least the required 9,585 minutes when the common end is treated as fresh. A combined stale-edge + 20-minute start-shortfall regression confirms that old-history backfill remains required.
- Exact PR head `27cfb349aba2e9b1d811422822243983caa4d38b` passed Ruff and **532 passed, 8 skipped**. All seven exact-head workflows passed, including the actual-table disposable PostgreSQL 16 checkpoint schema/RLS/grant/restart rehearsal, storage benchmark, secret history audit, dashboard build, and three Stage 3.2 PostgreSQL checks.
- The earlier head `675cbc995194170f6cf522bd36fd67ce2493249f` exposed one incorrect assertion in the new combined-overlap test; the code correctly withheld the stale-only label, and the assertion was corrected. The final exact-head CI above is green.
- This does not close Stage 4.2: the production Supabase pg_cron backfill job remains inactive, task-level runtime fairness/oldest-pending evidence is unavailable, and pair-specific Bitbank historical availability remains unverified. PR #224 remains open and unmerged. No production mutation, merge, deployment, R2 provisioning, archive export, or source deletion occurred.


### Explicit-date Bitbank 404 regression (2026-12-08 23:52 UTC)

The public client intentionally tolerates an ambiguous 404 / code 10000 only for its automatically selected current UTC day, where yesterday's closed candles remain available as a fallback. An explicit date request must not inherit that exception, even if the requested date is today. A new regression test checks explicit current-day and previous-day requests both preserve the HTTP 404/application code as errors; neither becomes an empty successful response. Exact PR head 69d82f085122e09f985988d05007fa9de2771866 passed Ruff and 533 tests (8 skipped), plus all seven exact-head workflows including the disposable PostgreSQL 16 checkpoint rehearsal. This strengthens the source-error boundary but does not establish pair-specific listing dates or historical retention.



### Task-level fairness telemetry and scheduler recheck (2026-12-09 23:55 UTC)

A source-level review traced the deployed worker path from `HistoricalBackfillWorker.run_cycle()` into `run_resumable_backfill_tasks()`:

- The worker uses a five-minute cycle interval, a 12-task per-cycle budget, and a deterministic rotating readiness window of four candidates. The rotation is based on the time bucket and stable pair ordering, so it continues across process restarts without relying on an in-memory counter.
- Unfinished scheduler rows are merged back into the task list even when their pair is no longer in the current readiness batch or their date has left the rolling horizon. The runner sorts never-attempted work before retries, then orders retries by oldest `last_started_at_ms` with original task order as a stable tie-breaker.
- Per-task JSON logs are emitted only after a task is actually attempted. They include pair/date/interval/state and candle counts, but not the task's enqueue age or the reason a task remained unvisited/deferred. The cycle summary reports aggregate attempted/completed/partial/failed/deferred/skipped counts and budget exhaustion, but no oldest pending age or stable list of pending task identities. Consequently, the existing production logs cannot prove sustained retry fairness or identify which task is aging.
- A deterministic four-pair readiness rotation is not equivalent to a fairness guarantee for the 129-task (43-pair × three-interval) backlog. The isolated 129-task model remains useful regression evidence, but must not be described as a production fairness pass.

A fresh read-only production check at 2026-12-09 23:54 UTC reconfirmed Supabase pg_cron job 1 remains configured as `*/5 * * * *` with `active=false`. The latest recorded run remains run 763 at 2026-12-08 23:05:00 UTC. No later run was recorded in the queried job history. The inactive flag was not changed. The separate GitHub Actions paper scheduler periodic trigger also remains paused; neither trigger may be re-enabled without separate explicit approval.

**Next Stage 4.2 engineering slice:** add bounded, low-cardinality task-age telemetry to the worker's cycle summary (oldest pending age, never-attempted count, retry-eligible count, cooldown-deferred count, budget-unvisited count, and bounded sample of stable task keys), with tests proving the metrics do not alter ordering, claims, pacing, or task budget. Avoid logging exchange payloads, credentials, or unbounded task lists. This code change should remain isolated on PR #224 and be validated on its exact head. Production fairness observation remains blocked until an independently authorized scheduler trigger is active.

No production data, schema, scheduler state, or runtime configuration was changed by this review. PR #224 remains open and unmerged; no deployment, R2 provisioning, archive export, or source deletion occurred. Paper mode remains enabled and live trading remains disabled.


### Bounded fairness telemetry implementation (2026-12-09 00:00 UTC)

Added observational fields to the resumable backfill cycle summary:
- pending task count before claims;
- never-attempted task count;
- retry-eligible count using the same 15-minute retry cooldown, five-minute abandoned-running recovery threshold, and interrupted-state exception as the claim path;
- not-yet-claimable retry estimate;
- oldest pending historical task date/UTC-midnight age (explicitly **not** queue wait age);
- oldest pending stable task key and a maximum-five-key sample in the existing deterministic task priority order;
- existing `unvisited_tasks` continues to report work left after the bounded task budget is reached.

The telemetry is calculated from the already-fetched scheduler snapshot before execution. It does not make additional database calls, change task sorting, alter claim decisions, or increase the 12-task deployed endpoint budget. The key sample is bounded to five entries; it contains stable pair/date/timeframe task identifiers only, not exchange payloads or credentials. Added a regression test with one never-attempted task, one retry-eligible task, and one retry-not-yet-claimable task; it asserts counts, bounded task-key sample, budget-unvisited count, and that the never-attempted task remains first.

This is an isolated code/test change on PR #224. It is not yet accepted until exact-head Ruff, full test suite, and all required workflows pass. Production scheduler job 1 remains inactive, so this telemetry cannot yet produce live fairness evidence. PR remains open/unmerged; no production change, merge, deployment, or R2 operation occurred.


The bounded metrics are also included in the existing authenticated-trigger cycle status response's safe summary allowlist. An API regression test verifies the counters, oldest historical-task identifier, and bounded key sample are exposed without returning the full task list. The status endpoint continues to return only an explicit allowlist of safe summary fields.


The background-cycle completion log now emits the same bounded fairness counters and a JSON-encoded sample capped at five task keys. This makes the metrics available in Render logs as well as the cycle status endpoint. The historical-age field is deliberately named to avoid implying queue-wait age; true enqueue time is not stored in the existing scheduler schema.


Exact-head validation for fairness telemetry — 2026-12-09 00:02 UTC:
- Code/test head `4242bb135a404eeaea9159dd9ac3cdbe5b3a26bf`: Ruff clean; **534 passed, 8 skipped**.
- All seven required workflows passed on that exact head: CI, Stage 4.2 PostgreSQL Checkpoint Schema Rehearsal, Stage 3.2 Activity Analytics, Risk Snapshot, Performance Summary, Secret history audit, and Dashboard Tailwind build.
- This validates the bounded counters, status API allowlist, and worker completion log format in CI. It does not establish production fairness because Supabase cron job 1 remains inactive; no production deployment or scheduler change was performed.


### Correction and extended production backfill observation — 2026-12-09 02:13 UTC

This section supersedes the earlier point-in-time statements that pg_cron job 1 was inactive and production fairness observation was blocked. Those earlier observations were accurate for their query times, but a fresh read-only check at 02:13 UTC now reports job 1 configured as `*/5 * * * *` with `active=true`.

- Supabase `cron.job_run_details` records 18 consecutive successful runs, IDs 771–788, from 00:45 through 02:10 UTC at five-minute cadence.
- Render recorded 18 corresponding completed backfill cycles from 00:47:13 through 02:12:31 UTC. Every cycle accepted the deployed `max_tasks=12` argument and reported 12 tasks attempted / 12 completed, with zero partial, failed, or deferred tasks. Every readiness scan reported zero query failures and zero unfinished-task recoveries. Each cycle exhausted its 12-task budget.
- Paginated task-level Render logs returned exactly 216 completion records across 28 distinct pairs and seven UTC dates (2026-11-30 through 2026-12-08). Aggregate candle counts were 134,016 received, 131,901 accepted, 2,115 duplicates, zero rejected, and 134,016 persisted.
- The per-cycle summaries also show completed-task skips increasing during the observation window (up to 29 in one cycle), while the worker continued attempting and completing 12 other tasks per cycle. This is useful evidence of actual backlog throughput, but the log sample does not expose enqueue timestamps or exact pending-task age.
- Pair coverage is not yet uniform: only 28 of the 43-pair history universe appear in this task-log window, with different task counts by pair. This is not enough to declare starvation or fairness failure, but it means sustained all-pair fairness is not yet demonstrated.

**Interpretation and boundary:** the observed production worker predates PR #224's exact timestamp fingerprint checkpoint implementation and bounded fairness telemetry. The 216 successful task logs establish throughput and ingestion outcomes only; they do not prove exact persisted timestamp-set verification, historical completeness for every pair/date, or retry fairness. The telemetry fields added to PR #224 are not present in these deployed logs because the PR remains unmerged and undeployed. Continue read-only monitoring and isolated deterministic regression work; do not alter cron cadence/budget, merge, deploy, or modify production data/schema without separate approval. No production mutation occurred during this observation.


### Read-only first-persisted-candle boundary snapshot — 2026-12-09 02:20 UTC

A grouped read-only query of `public.market_events` for `exchange='bitbank'` and `event_type='candle'`, grouped by pair and payload interval, found the following earliest currently stored event timestamps:

| Interval | Earliest stored event (UTC) | Pairs | Raw event rows in those groups |
|---|---|---:|---:|
| 1min | 2026-11-30 00:00 | 19 | 121,262 |
| 1min | 2026-12-08 00:00 | 24 | 37,947 |
| 5min | 2026-11-30 00:00 | 19 | 23,556 |
| 5min | 2026-12-08 00:00 | 24 | 7,549 |
| 15min | 2026-11-30 00:00 | 17 | 7,240 |
| 15min | 2026-12-08 00:00 | 26 | 2,707 |

This is a snapshot of the earliest event timestamps currently persisted in the hot event table, not a Bitbank listing-start or retention catalogue. It does not prove that the exchange did not publish earlier candles, that the first stored date is complete, or that the later-starting pairs are newly listed. The grouping does not apply the checkpoint reader's exact closed-candle/source/timestamp-set verification, and raw event row counts may include repeated event timestamps or multiple sources. Do not classify a pair as permanently unavailable from this snapshot.

**Follow-up:** pair-specific availability still needs authoritative listing/retention evidence or a separately approved, bounded historical source probe with exact-date semantics. No production data, schema, scheduler, or runtime configuration was changed by this read-only query.


### Follow-up production read-only snapshot — 2026-12-09 02:28 UTC

A further read-only check confirms Supabase pg_cron job 1 remains active on `*/5 * * * *`. The latest 12 recorded runs (run IDs 780–791, 01:30–02:25 UTC) all succeeded. Render logged three additional completed cycles at 02:17:21, 02:22:18, and 02:27:22 UTC; each reported 12 tasks attempted and completed, with zero failed or deferred tasks. This is additional throughput evidence only; the PR's new fairness telemetry is not deployed.

The detailed task-completion log slice after the 02:12:31 cycle boundary contained 36 task completion records for those three cycles, distributed across five pairs: `sol_jpy` (3), `xlm_jpy` (2), `sui_jpy` (7), `ada_jpy` (12), and `avax_jpy` (12). This short sample demonstrates uneven task distribution, but is not sufficient to conclude starvation: it does not include a full backlog cycle, enqueue ages, or the PR's pending-task telemetry. Do not treat the separate 43-pair market-data inventory as proof that all 43 pairs received backfill tasks.

A grouped read-only snapshot of the current hot `market_events` table shows candle rows for all 43 pairs in all three required intervals. Earliest currently persisted event boundaries remain split by pair cohort:

| Interval | First persisted timestamp | Pairs | Rows |
|---|---|---:|---:|
| 1min | 2026-11-30 00:00 UTC | 21 | 139,145 |
| 1min | 2026-12-08 00:00 UTC | 22 | 35,041 |
| 5min | 2026-11-30 00:00 UTC | 21 | 26,535 |
| 5min | 2026-12-08 00:00 UTC | 22 | 6,966 |
| 15min | 2026-11-30 00:00 UTC | 19 | 8,332 |
| 15min | 2026-12-08 00:00 UTC | 24 | 2,523 |

Latest persisted timestamps in this snapshot were 02:26–02:27 UTC for 1min, 02:15 UTC for 5min, and 02:00 UTC for 15min on 2026-12-09. These are raw hot-table presence and freshness observations, not exact expected timestamp membership, closed-candle validation, daily continuity, or Bitbank listing/retention evidence. No pair is classified permanently unavailable from this snapshot.

The seven required GitHub Actions workflows were rechecked on PR head `37fdc9411f8f903152904e83a04b9418994ff933`; all seven completed successfully (CI, Stage 4.2 PostgreSQL rehearsal, three Stage 3.2 PostgreSQL checks, secret-history audit, and dashboard Tailwind build). The paper-scheduler workflow file on the PR branch is byte-for-byte identical to the current `main` file; its periodic schedule remains paused on both refs, with manual dispatch retained. This PR therefore introduces no additional scheduler cadence change relative to current main.

No production data/schema/scheduler/runtime configuration was changed by these checks. PR #224 remains open and unmerged; the additive checkpoint table is not deployed. Paper mode remains enabled and live trading remains disabled.


### Production scheduler-to-candle reconciliation — 2026-12-09 03:06 UTC

A read-only reconciliation compared the nine-day task horizon (2026-11-30 through 2026-12-08 UTC), the 43-pair universe observed in `market_events`, and the persisted `paper_scheduler_jobs` keys. The expected grid contains 43 × 9 × 3 = **1,161 pair/day/timeframe tasks**.

**Scheduler state snapshot:**
- 1,161 / 1,161 expected task keys exist and currently report `last_state='completed'`.
- 0 running, 0 failed, 0 never-seen, and 0 other-state tasks in this expected grid.
- No completed task in the grid has a null `last_success_at_ms`.
- This is scheduler metadata only; it does not establish candle coverage or identify why an individual historical fetch completed.

**Candle coverage snapshot:** a separate read-only daily aggregation counted distinct UTC candle timestamps for each pair/day/timeframe, accepting `rest_historical` rows and closed stream candles only. A day was classified as fully present only when its distinct count matched 1,440 / 288 / 96 for 1m / 5m / 15m, its first and last timestamps matched the UTC-day boundaries, and no adjacent timestamps were separated by more than one interval.

| Interval | Expected cells | Full daily cells | Empty daily cells | Partial/gapped cells |
|---|---:|---:|---:|---:|
| 1min | 387 | 148 | 239 | 0 |
| 5min | 387 | 144 | 243 | 0 |
| 15min | 387 | 140 | 247 | 0 |
| **Total** | **1,161** | **432** | **729** | **0** |

The 729 empty cells are pair/date/timeframe combinations with no qualifying persisted candle rows in that UTC day; they are not partial days. The 432 full cells passed the bounded count/boundary/adjacent-gap test. This does not establish that Bitbank actually offered every missing pair/date, and it is not a substitute for the PR's expected-timestamp fingerprint verifier or the selector's full OHLC/readiness checks.

**Interpretation:** the current scheduler table reports every expected task as completed even though 729 corresponding daily cells have no qualifying candle rows. This is exactly why scheduler completion cannot be treated as historical-data proof. The current source code retries a completed task when its persisted daily count is zero, while a positive count remains insufficient to certify exact completeness for legacy tasks. PR #224 adds the missing exact timestamp-set checkpoint logic, but remains unmerged and undeployed. The read-only snapshot cannot determine whether each empty cell reflects a legacy completion outcome, a Bitbank empty/unavailable response, pair listing boundaries, or another historical source condition.

**Next acceptance work:** correlate task-level `last_error` / claim and completion times with the 729 empty cells; keep ambiguous source outcomes retryable and do not introduce a permanent-unavailable classification without pair-specific evidence. Reconcile the 432 full cells through exact timestamp membership and the existing selector OHLC/readiness path before claiming full Stage 4.2 coverage. No production rows, schema, scheduler state, cadence, or runtime configuration were changed by these queries. Paper mode remains enabled and live trading remains disabled.


**Follow-up on the empty-cell task records (same 03:06 UTC read-only session):** all 729 empty cells join to scheduler rows still marked `completed`, and all 729 have no `last_error` text. By interval: 239 empty 1m cells, 243 empty 5m cells, and 247 empty 15m cells. Their scheduler completion timestamps are populated. The current scheduler schema therefore does not retain a reason that explains these empty historical days. This strengthens the audit finding that the legacy task state is insufficient for provenance; it does not establish that the exchange returned an empty response. Do not convert these records into terminal unavailable states without source evidence.


The same daily grid was grouped by pair to measure days with all three timeframes fully present. Across the nine-day window, only 2 pairs have 8 complete multi-timeframe days; 16 pairs have only 1 complete multi-timeframe day:

| Complete 1m+5m+15m days | Pair count | Pairs |
|---:|---:|---|
| 8 | 2 | `ltc_jpy`, `pol_jpy` |
| 7 | 3 | `link_jpy`, `mana_jpy`, `sol_jpy` |
| 6 | 5 | `avax_jpy`, `btc_jpy`, `doge_jpy`, `eth_jpy`, `render_jpy` |
| 5 | 5 | `ada_jpy`, `arb_jpy`, `bcc_jpy`, `sky_jpy`, `xrp_jpy` |
| 4 | 2 | `flr_jpy`, `sui_jpy` |
| 3 | 2 | `boba_jpy`, `dai_jpy` |
| 2 | 8 | `astr_jpy`, `klay_jpy`, `lpt_jpy`, `mona_jpy`, `oas_jpy`, `omg_jpy`, `qtum_jpy`, `sand_jpy` |
| 1 | 16 | `ape_jpy`, `atom_jpy`, `axs_jpy`, `bat_jpy`, `bnb_jpy`, `chz_jpy`, `cyber_jpy`, `dot_jpy`, `gala_jpy`, `grt_jpy`, `imx_jpy`, `mask_jpy`, `op_jpy`, `trx_jpy`, `xlm_jpy`, `xym_jpy` |

This distribution is a hot-table snapshot, not a proof of listing dates or exchange retention. It does show that “all 43 pairs have some candles” is materially weaker than “all 43 pairs have the required nine-day multi-timeframe history.” Keep the latter acceptance gate open.


### Runtime follow-up after the 03:06 UTC reconciliation — 2026-12-09 03:10 UTC

Read-only Supabase and Render checks confirm the deployed trigger is still active: pg_cron job 1 is `*/5 * * * *`, and the 03:10:00.170 UTC run succeeded.

Render logs contain eight additional completed cycles from 02:30:28 through 03:07:25 UTC. Each reported 12 attempted / 12 completed, zero failed, and zero deferred tasks. Each cycle scanned a 43-pair history universe in a four-pair readiness batch and reported four pairs needing history; `skipped_completed` ranged from 12 to 51. All eight cycles exhausted the 12-task budget. The 03:10 cycle had been accepted and its readiness scan was still in progress at the end of this observation.

This confirms continuing bounded throughput under the deployed five-minute trigger. It does not resolve the 729 empty daily cells or prove all-pair fairness: the deployed worker predates PR #224's pending-task age and bounded task-key telemetry, and the logs do not identify which of those empty pair/date/timeframe cells were visited in these cycles. Do not infer that 96 attempted tasks equal 96 distinct or newly completed historical days; retries and previously completed tasks are possible.

No cron cadence, task budget, production data, schema, or runtime configuration was changed by this observation. The checkpoint implementation and fairness telemetry remain unmerged and undeployed.


### Correction: event-table reset explains most apparent empty historical cells — 2026-12-09 03:17 UTC

A follow-up read-only comparison materially changes the interpretation of the 03:06 snapshot above. The earlier report correctly counted current UTC-day candle rows, but it did not account for the recent reset of the `market_events` table.

Across every currently present `market_events` source/type, the earliest `received_at_ms` is clustered at 2026-12-08 23:05 UTC:
- ticker / socketio: 23:05:05.044
- trade / socketio: 23:05:27.997
- candle / aggregated_trade: 23:05:34.001
- candle / rest_historical: 23:05:45.051

No currently retained market event row predates this cluster. This is strong evidence that the market-event data was cleared/reset at approximately 23:05 UTC on 2026-12-08 and then began repopulating. The exact actor, SQL operation, and mechanism are not recorded in the retained rows, so this document does not attribute the reset to a person or a particular command.

A fresh join of the same 43-pair × 9-day × 3-interval grid to scheduler state found 1,161 cells:
- 705 cells currently empty, all with scheduler tasks whose last completion timestamp predates the 23:05 UTC event-table reset.
- 456 cells currently non-empty, all with scheduler tasks whose last completion timestamp is at or after the reset.
- 0 empty cells with a post-reset completion timestamp; 0 empty cells without a scheduler row.

A fresh exact daily coverage aggregation at 03:17 UTC gives:

| Interval | Expected cells | Full UTC days | Empty UTC days | Partial/gapped |
|---|---:|---:|---:|---:|
| 1min | 387 | 155 | 232 | 0 |
| 5min | 387 | 152 | 235 | 0 |
| 15min | 387 | 149 | 238 | 0 |
| **Total** | **1,161** | **456** | **705** | **0** |

**Revised interpretation:** the 705 empty cells are explained by historical market-event rows no longer being present after the apparent table reset, while their scheduler metadata survived. They are not evidence that Bitbank returned empty history, that 705 tasks failed, or that the backfill worker permanently skipped those dates. The earlier statement that all 729 empty cells represented an unresolved source-provenance gap is superseded. The 03:06 snapshot's 432 full / 729 empty counts were a point-in-time pre-repopulation snapshot; the later 03:17 snapshot is now the current one.

This also explains why scheduler completion cannot certify the *current* state of the event table: scheduler job rows survived while the corresponding market-event rows did not. A safe post-reset acceptance process must compare retained scheduler metadata to actual exact timestamp membership and re-fetch missing rows; it must not assume that a pre-reset `completed` state still means data is present. PR #224's exact timestamp-set checkpoint verifier helps prevent false skips when checkpoint rows exist, but its acceptance must still be tested against a table-reset scenario and legacy completed scheduler rows without valid checkpoints.

No production rows, schema, cron configuration, cadence, or runtime settings were changed by these read-only checks. Paper mode remains enabled and live trading remains disabled.


### Superseding post-reset production reconciliation — 2026-12-09 07:06 UTC

This observation supersedes the 03:17 UTC point-in-time counts above; the 03:17 interpretation of the reset itself remains unchanged.

- The active production pg_cron job continued at five-minute cadence. Its latest 12 recorded invocations (06:10–07:05 UTC) all succeeded.
- Render recorded 13 completed cycles from 06:00–07:02 UTC: 12 cycles completed 12 tasks each and one completed 11; all had zero partial, failed, or deferred tasks. A further 07:05 cycle had started before the observation cutoff.
- Task-level logs from 06:00–07:05 UTC contained 158 successful completion records across 30 distinct pairs. Each record had matching received/persisted counts (1,440 for 1m, 288 for 5m, or 96 for 15m as applicable). This is count-level evidence from the pre-PR worker, not exact timestamp-set verification.
- The refreshed nine-day grid now contains 1,007 full cells and 154 empty cells, with zero partial/gapped non-empty cells: 339/387 full for 1m, 337/387 for 5m, and 331/387 for 15m. The preceding snapshot had 1,004 full / 157 empty, so three additional cells became populated.
- All 154 remaining empty cells still join to scheduler rows marked completed before the approximately 23:05 UTC market-event reset. All 1,007 populated cells have post-reset completion timestamps. No running historical task remained at the final read.
- The remaining empty cells are concentrated in a smaller set of pairs/dates (for example, op_jpy has 24 empty cells and xym_jpy has 12 in this horizon); this is a backlog distribution, not evidence of permanent exchange unavailability. Pair eligibility and authoritative listing/retention boundaries are still not established by these counts.

**Acceptance remains open:** the production legacy worker is making measurable progress, but its matching received/persisted counts cannot certify exact timestamp membership. The PR's fingerprint-based skip verification and bounded pending-task telemetry are still unmerged and undeployed. Continue read-only observation and isolated validation; do not alter production cron cadence/budget, schema, data, or live-trading settings without separate approval.


### Superseding post-reset production reconciliation — 2026-12-09 07:12 UTC

This read-only snapshot supersedes the 07:06 UTC coverage counts above; the reset interpretation remains unchanged.

- The exact nine-day grid (2026-11-30 through 2026-12-08; 43 pairs × 3 intervals × 9 days) contains **1,013 full cells, 148 empty cells, and 0 partial/gapped non-empty cells**. Full means the retained `rest_historical` candle timestamp count meets the expected 1,440 / 288 / 96 values for 1m / 5m / 15m respectively.
- All **148 remaining empty cells** join to scheduler rows still marked `completed` whose last completion timestamps predate the approximately 23:05 UTC 2026-12-08 event-table reset. They comprise 55 pair/day groups. No missing cell in this snapshot has a post-reset completion timestamp.
- Production Render logs from 07:00, 07:05, and 07:10 UTC show three accepted five-minute cycles: 12, 12, and 6 tasks completed respectively (30 successful task completions total), with zero partial, failed, or deferred tasks. The same cycles reported 91, 69, and 48 `skipped_completed` task slots (208 total). Readiness scans saw 43 history-universe pairs, 17 scanner-eligible pairs, four-pair readiness batches, and zero readiness-query failures.
- The cycles demonstrate that eligible work is progressing, but the skipped-completed count and the 148 still-empty cells demonstrate the unresolved legacy-state mismatch: the deployed worker trusts pre-reset scheduler completion and cannot distinguish those rows from currently persisted history. Matching received/persisted counts on newly completed tasks do not prove exact timestamp-set membership.
- Latest exact-head GitHub Actions validation on this PR head passed all seven workflows. CI reports Ruff clean and **535 passed, 8 skipped**; the earlier intermittent aiosqlite event-loop warning did not recur in this run. The disposable PostgreSQL checkpoint/RLS/grant/restart and storage-growth rehearsal passed.
- PR #224 remains open, mergeable, unmerged, and undeployed. Production `paper_backfill_checkpoints` remains absent. No production data, schema, scheduler settings, cron cadence, or runtime configuration was changed. Paper mode remains enabled and live trading remains disabled.

**Acceptance remains open:** the next safe gate is explicit approval to merge/deploy the additive checkpoint verifier, followed by production exact-timestamp reconciliation and recovery measurement. Until then, continue read-only monitoring; do not merge, deploy, or change production state.


### Bitbank source-boundary evidence check — 2026-12-09

Reviewed Bitbank's current official public API documentation and pair catalogue while investigating the remaining empty history cells.

- The documented public candlestick endpoint is `GET /{pair}/candlestick/{candle-type}/{YYYY}`; for `1min`, `5min`, and `15min`, the date parameter is `YYYYMMDD`. The documented response includes OHLCV values and Unix-millisecond candle timestamps.
- The official pair catalogue exposes an `Order suspended flag (delisted)` for each pair. This is useful current pair-status evidence, but it is not a historical listing-start date.
- The reviewed public documentation does **not** specify a per-pair first-available candle date, a historical retention boundary, or a guarantee that a successful empty response means the pair never traded on that date. Direct requests to the public API endpoint were not accessible through the documentation retrieval channel, so no live endpoint response is claimed here.
- Therefore, neither an empty local day nor an ambiguous HTTP/API error is sufficient to classify a pair/date as permanently unavailable. Keep those tasks retryable/unverified unless a pair-specific authoritative source or an actual validated endpoint response establishes the boundary.

Sources:
- Bitbank official public API documentation: https://github.com/bitbankinc/bitbank-api-docs/blob/master/public-api.md
- Bitbank official pair catalogue: https://github.com/bitbankinc/bitbank-api-docs/blob/master/pairs.md

No production requests, data, schema, scheduler state, or configuration were changed during this documentation review.


### Superseding production reconciliation — 2026-12-09 07:40 UTC

A fresh read-only reconciliation after the 07:15–07:35 UTC production cycles supersedes the 07:12 coverage snapshot above.

- The nine-day, 43-pair × 3-timeframe grid now has **1,070 full cells, 91 empty cells, and 0 partial/gapped non-empty cells** (up from 1,013 full / 148 empty at 07:12 UTC).
- The 91 remaining empty cells are all associated with scheduler jobs whose latest completion timestamps predate the approximately 23:05 UTC 2026-12-08 market-event reset. No missing cell has a post-reset completion timestamp; no task is currently running.
- The missing cells are concentrated in recent historical dates: OP_JPY has 12 (2026-12-04 through 2026-12-07), CYBER_JPY 10, BTC_JPY 9, CHZ_JPY 5; most other affected pairs have only the three timeframes for 2026-12-07. The snapshot contains no missing 2026-12-08 cells.
- Render logs show successful legacy-worker recovery of previously completed scheduler tasks, including OP_JPY 2026-11-30 through 2026-12-03. In the 07:35 cycle, readiness found only one of the four sampled pairs still needing history and executed three tasks successfully. Across 07:15–07:35 cycles there were no partial, failed, deferred, or readiness-query-failure counts. This is measurable progress by the currently deployed worker, but it is not evidence that the PR's exact timestamp fingerprint verifier is live.
- Production still has 673,783 retained historical candle rows at the 07:40 UTC snapshot, zero running scheduler jobs, and no `paper_backfill_checkpoints` table. The production schema remains unchanged.
- PR #224 remains open, mergeable, unmerged, and undeployed. Its latest source-code validation is still the successful CI/schema rehearsal on code commit `f1586ac97ed753eb9f2867ecfefe28d92b256819`; subsequent commits are documentation-only. CI reported 535 passed, 8 skipped, Ruff clean, and no recurrence of the earlier aiosqlite warning.

**Interpretation:** the legacy scheduler is gradually repairing the reset-era missing cells by re-fetching older tasks after their retry interval. This reduces the immediate gap but does not remove the need for exact timestamp-set verification: completion status and count-level logs remain insufficient to certify the persisted timestamp set. Continue read-only monitoring; merge/deploy still requires explicit approval.
