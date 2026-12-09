# Stage 4.2 production reconciliation — 2026-12-09 08:06 UTC

## Read-only coverage snapshot

The production historical-candle grid covers 43 pairs × 3 intervals × 9 UTC dates (2026-11-30 through 2026-12-08), or 1,161 expected pair/interval/day cells. The query counts distinct candle payload timestamps, grouped by payload pair/interval and UTC day, for `source='rest_historical'`.

| Status | Cells |
|---|---:|
| Full nominal daily timestamp count | 1,123 |
| Partial | 0 |
| Empty | 38 |
| Total | 1,161 |

Coverage is **96.7%** by this nominal-count metric. This is a row-count coverage indicator, not the Stage 4.2 exact timestamp-fingerprint acceptance test. The remaining 38 empty cells are grouped into 14 pair/day groups across 11 pairs:

| Pair | UTC date | Missing intervals |
|---|---|---|
| cyber_jpy | 2026-12-07 | 1min, 5min, 15min |
| dai_jpy | 2026-12-07 | 1min, 5min, 15min |
| grt_jpy | 2026-12-07 | 1min, 5min, 15min |
| imx_jpy | 2026-12-07 | 1min, 5min, 15min |
| klay_jpy | 2026-12-07 | 1min, 5min, 15min |
| op_jpy | 2026-12-04 | 1min, 5min, 15min |
| op_jpy | 2026-12-05 | 1min, 5min, 15min |
| op_jpy | 2026-12-06 | 1min, 5min, 15min |
| op_jpy | 2026-12-07 | 1min, 5min, 15min |
| pol_jpy | 2026-12-07 | 1min, 5min, 15min |
| qtum_jpy | 2026-12-07 | 1min, 5min, 15min |
| xym_jpy | 2026-12-07 | 1min, 5min, 15min |
| mona_jpy | 2026-12-07 | 15min |
| trx_jpy | 2026-12-07 | 15min |

No partial cells were observed. Empty does not establish permanent pair/date unavailability; do not infer a terminal unavailable state from this snapshot.

## Scheduler and runtime observations

- Supabase pg_cron job 1, `sanny-crypto-historical-backfill`, is active with schedule `*/5 * * * *`.
- Render log summaries at 07:52:31, 07:57:21, 08:02:35, and 08:06:07 UTC report respectively 12, 11, 12, and 3 tasks completed.
- All four summaries report zero partial, failed, and deferred tasks and zero readiness-query failures. The 08:06:07 cycle reports one pair still needing history in its four-pair readiness sample.
- Task-level examples in the same window show received = accepted = persisted, with zero duplicates/rejections for the displayed completed CHZ_JPY and GALA_JPY tasks.
- The readiness scan is bounded to four of the 43 history-universe pairs per cycle; a single sample is not a full-universe readiness proof.
- The rolling coverage increased from 1,103 full / 58 empty cells in the preceding 07:55 UTC audit to 1,123 full / 38 empty at this snapshot. This is a 20-cell net improvement; the query is a current snapshot, not a causal attribution to any single cycle.

## PR and deployment boundary

PR #224 remains open, mergeable, and unmerged. The exact source-code commit `0e10b2e4c54391b3bd5d253c98ebae43bcd9c361` has all seven required workflows completed successfully. The later PR head `f194157198078f834aa69ff7e7e549d9cbeb5a40` contains documentation-only changes after that code validation. No unresolved inline review threads were found.

Production still has no `public.paper_backfill_checkpoints` table. The new exact timestamp-fingerprint verifier is therefore not deployed. The observed coverage and logs describe the legacy deployed worker and cannot certify exact timestamp-set equality or Stage 4.2 acceptance.

No production schema, candle rows, scheduler settings, or trading configuration were changed during this audit. Paper mode remains enabled and `LIVE_TRADING_ENABLED=false`. No merge or deployment is authorized by this report. Cloudflare R2 remains the planned archive target for Stage 4.3; no new storage service is being provisioned.

## Next acceptance work

1. Continue read-only coverage and task-level monitoring until the remaining 38 empty cells are reconciled or supported by authoritative pair/date availability evidence.
2. Keep ambiguous empty/404/code-10000 outcomes unverified and retryable; do not create successful empty fingerprints.
3. Keep PR #224 unmerged until explicit approval. After separately approved merge/deploy, validate table creation/RLS, exact timestamp membership, legacy-task repair, retry fairness, and five-minute scheduler health before accepting Stage 4.2.

## Exact scheduler-to-candle reconciliation — 2026-12-09 08:09 UTC

A second read-only query joined all 38 empty coverage cells to their exact scheduler keys using the runner's canonical key format (`candle-bf-<pair-with-hyphens>-<YYYYMMDD>-<interval>`). **All 38 missing cells have a corresponding scheduler row marked `completed`, with a non-null start/completion timestamp and no recorded error.** None is absent from the scheduler table or visibly pending in the legacy scheduler state.

This is the concrete production example of the Stage 4.2 correctness gap: scheduler completion state is not proof that the expected candle timestamps were persisted. It also explains why the legacy worker may skip these tasks despite empty historical cells. The exact timestamp-fingerprint verifier in PR #224 is designed to treat these legacy completed rows as unverified and re-fetch/reconcile them; it is not deployed yet.

The join is based on the runner's canonical hyphen-normalized pair key. An initial exploratory join using underscore-form pair names returned no matches; that join was discarded and not used for conclusions. The corrected canonical-key join returned a completed scheduler record for every one of the 38 empty cells.

No production data, schema, scheduler state, or configuration was modified. This read-only finding does not authorize PR merge or deployment.

## Follow-up read-only production snapshot — 2026-12-09 08:30 UTC

A fresh coverage query at 08:30 UTC re-counted distinct persisted timestamps across the same 43-pair × 3-interval × 9-day grid (1,161 cells):

| Status | Cells |
|---|---:|
| Full nominal daily timestamp count | 1,151 |
| Partial | 0 |
| Empty | 10 |
| Total | 1,161 |

Coverage is now **99.1%** by the nominal-count metric. Relative to the 08:06 snapshot, 28 formerly empty cells are now full; this is a net snapshot change and is not attributed to any single scheduler invocation. No partial cells were found.

The 10 remaining empty cells are:

| Pair | UTC date | Interval | Persisted / expected |
|---|---|---|---:|
| cyber_jpy | 2026-12-07 | 1min | 0 / 1,440 |
| cyber_jpy | 2026-12-07 | 5min | 0 / 288 |
| cyber_jpy | 2026-12-07 | 15min | 0 / 96 |
| dai_jpy | 2026-12-07 | 1min | 0 / 1,440 |
| dai_jpy | 2026-12-07 | 5min | 0 / 288 |
| dai_jpy | 2026-12-07 | 15min | 0 / 96 |
| mona_jpy | 2026-12-07 | 15min | 0 / 96 |
| xym_jpy | 2026-12-07 | 1min | 0 / 1,440 |
| xym_jpy | 2026-12-07 | 5min | 0 / 288 |
| xym_jpy | 2026-12-07 | 15min | 0 / 96 |

All 10 remaining empty cells still join to canonical scheduler rows whose `last_state` is `completed` and whose `last_error` is null. This confirms the completion-vs-persisted-timestamp mismatch remains for these cells in the deployed legacy worker. Empty remains unverified, not proof of permanent source unavailability.

Supabase cron job 1 remains active at `*/5 * * * *`. Its eight most recent recorded invocations from 07:55 through 08:30 UTC all report `succeeded`; the 08:00, 08:05, 08:10, 08:15, 08:20, 08:25, and 08:30 runs are individually visible as successful. The most recent backfill scheduler task recorded at 08:30 UTC completed with no error. The latest Render deployment is still commit `563465595a132f02c92abf9eaeafb29dd9e4ea18` (message: “Pause scheduled paper cycles during data-minimal development”); the historical backfill cron is demonstrably still running. This does not assert that the separate scheduled paper-trading cycle is active.

The latest PR #224 head remains documentation-only relative to the validated code change. All seven workflows fetched for the validated code commit `0e10b2e4c54391b3bd5d253c98ebae43bcd9c361` completed successfully; the latest head `e36c5aa9977cf07881e91995c6e6be609915ae40` also has seven successful workflow runs. The checkpoint table is still absent in production, so exact fingerprint verification remains undeployed.

No production writes, schema changes, scheduler edits, merges, or deployments were performed in this follow-up. Paper mode remains the only permitted trading mode and live trading stays disabled. Cloudflare R2 remains the existing planned archive target; no new archive service is required.


## Follow-up read-only production snapshot — 2026-12-09 08:35 UTC

A fresh read-only recount of the same 43-pair × 3-interval × 9-day horizon (1,161 cells) found:

| Status | Cells |
|---|---:|
| Full nominal daily timestamp count | 1,154 |
| Partial | 0 |
| Empty | 7 |
| Total | 1,161 |

Nominal row-count coverage is **99.4%**. Compared with 08:30 UTC, three previously empty cells now meet their expected daily row counts; this is a net snapshot improvement, not attribution to a particular cron run. No partial cells were observed. This remains a count-based indicator, not exact timestamp-set fingerprint acceptance.

The seven remaining empty cells are all on 2026-12-07 and still have matching canonical scheduler rows marked `completed` with no error:

| Pair | Interval | Persisted / expected |
|---|---|---:|
| cyber_jpy | 1min | 0 / 1,440 |
| cyber_jpy | 5min | 0 / 288 |
| cyber_jpy | 15min | 0 / 96 |
| dai_jpy | 1min | 0 / 1,440 |
| dai_jpy | 5min | 0 / 288 |
| dai_jpy | 15min | 0 / 96 |
| mona_jpy | 15min | 0 / 96 |

The earlier xym_jpy 2026-12-07 three-interval gap is now full by nominal row count. No claim is made about the exact timestamp sequence for those newly full cells.

Supabase cron job 1 remains active at `*/5 * * * *`; the 08:35:00 UTC invocation (run 866) succeeded. PR #224 remains open and unmerged, and `public.paper_backfill_checkpoints` remains absent from production. Therefore the deployed worker still lacks the exact timestamp-fingerprint verification needed for Stage 4.2 acceptance.

No production data, schema, scheduler, deployment, or trading configuration was changed. Keep paper-only operation; `LIVE_TRADING_ENABLED=false`. Cloudflare R2 remains the planned existing archive target for Stage 4.3.


## Follow-up read-only production snapshot — 2026-12-09 08:43 UTC

A fresh recount of the nine-day coverage grid found **1,154 full / 7 empty / 0 partial** cells out of 1,161 (99.4% nominal row-count coverage), unchanged from the 08:35 UTC snapshot. The seven remaining empty cells are still the three 2026-12-07 intervals for `cyber_jpy`, the three for `dai_jpy`, and `mona_jpy` 15min. All seven continue to join to canonical scheduler rows marked `completed` with no error and non-null start/completion timestamps.

Render application logs clarify the recent worker behavior:
- The 08:35 UTC backfill cycle used `max_tasks=12`, scanned four readiness pairs, and found one pair needing history. It retried all three `xym_jpy` tasks for 2026-12-07; each returned and persisted the exact nominal count (1,440 / 288 / 96), with zero duplicates or rejections. The subsequent coverage query confirms those three cells are now full.
- The 08:40 UTC cycle scanned a different four-pair readiness batch, reported `pairs_needing_history=0`, and attempted zero tasks. This does not prove the remaining seven cells are unavailable; the readiness scan is a bounded four-pair sample of the 43-pair history universe.
- The 08:35 and 08:40 Supabase cron invocations both succeeded. The five-minute cron remains active.

This evidence shows the legacy worker can recover some completed-but-empty tasks when the bounded readiness scan rediscovers them, but the remaining seven are not yet reconciled and scan sampling has not produced a retry for them in the observed 08:40 cycle. It is not a retry-fairness acceptance pass. PR #224 remains open/unmerged and the production checkpoint table remains absent; exact timestamp-fingerprint verification is still not deployed.

No production data/schema/config/scheduler edits, merge, or deployment were made. Paper-only mode remains; `LIVE_TRADING_ENABLED=false`. Existing Cloudflare R2 remains the planned Stage 4.3 archive target.


## Follow-up read-only production snapshot — 2026-12-09 09:03 UTC

The nine-day candle grid now reports **1,160 full / 1 empty / 0 partial** cells out of 1,161, or **99.9% nominal row-count coverage**. The only remaining empty cell is:

| Pair | UTC date | Interval | Persisted / expected |
|---|---|---|---:|
| mona_jpy | 2026-12-07 | 15min | 0 / 96 |

The six prior `cyber_jpy` and `dai_jpy` empty cells now meet their nominal expected row counts. Their scheduler rows were retried at approximately 08:55 UTC and are marked completed with no error. The earlier `xym_jpy` gaps also remain full. These are row-count observations only; exact timestamp-set equality is still not certified.

Supabase historical-backfill cron job 1 remains active at `*/5 * * * *`. Runs 868–871 (08:45, 08:50, 08:55, and 09:00 UTC) all report `succeeded`. Production still has no `public.paper_backfill_checkpoints` table, and PR #224 remains open/unmerged; Stage 4.2 is therefore not accepted.

### Separate paper-entry scheduler observation

A read-only query found the `autonomous-paper-entry` scheduler row in `running` state with a start timestamp of 09:03:00.172 UTC. The latest Render deployment remains commit `563465595a132f02c92abf9eaeafb29dd9e4ea18`, whose message says scheduled paper cycles are paused. The Render environment-variable inventory includes the paper-entry and trading-mode controls, but the inventory API exposes key names only, not values. A Render log at 09:03:07 reports a paper-entry news refresh completed with one failed source; this alone does not prove an order attempt. Read-only counts since the scheduler row's 09:03 start found zero new paper orders, fills, ledger entries, or paper-entry decision-audit rows. The row's running state is being treated as an unresolved runtime-status discrepancy, not as evidence of trading activity. No scheduler cancellation or configuration change was made.

No production data, schema, scheduler, deployment, or trading configuration was changed. No order was placed. Keep live trading disabled and do not infer the separate paper-entry scheduler's effective enablement from the variable-name inventory alone. Cloudflare R2 remains the existing planned Stage 4.3 archive target.


## Follow-up read-only production snapshot — 2026-12-09 09:19 UTC

The nine-day historical-candle grid was re-counted across 43 pairs × 3 intervals × 9 UTC dates (1,161 cells). The result is **1,161 full / 0 empty / 0 partial** by nominal daily timestamp count. This is 100% nominal row-count coverage, not exact timestamp-fingerprint acceptance: a full count alone cannot prove that every expected timestamp is present.

The final previously empty cell, `mona_jpy` / 2026-12-07 / `15min`, was retried by its canonical scheduler task at 09:10:00.686 UTC and completed at 09:10:00.687 UTC with no error. A direct read-only candle query confirmed **96 rows and 96 distinct timestamps**, spanning the expected UTC day. Thus the last known empty cell is now full by count and uniqueness.

Supabase pg_cron job 1, `sanny-crypto-historical-backfill`, remains active on `*/5 * * * *`. Production still has no `public.paper_backfill_checkpoints` table. PR #224 remains open and unmerged, so the exact timestamp-fingerprint verifier has not been deployed and Stage 4.2 is not accepted.

### Autonomous paper-entry status reconciliation

The `autonomous-paper-entry` scheduler row that was observed running at 09:03 UTC has since completed: `last_state=no_trade`, started 09:03:00.172 UTC, completed 09:07:00.742 UTC, with no recorded error. Since that start timestamp, read-only counts show zero new paper orders, zero fills, and zero ledger entries; one paper-entry decision-audit row was generated. This is consistent with a completed no-trade evaluation, not evidence of an executed order. No scheduler/configuration change was made.

No production data, schema, scheduler settings, deployment, or trading configuration was changed. The audit was read-only. Maintain paper-only operation and keep `LIVE_TRADING_ENABLED=false`. Cloudflare R2 remains the existing planned Stage 4.3 archive target; no additional archive service is needed.


## Exact UTC timestamp-set audit — 2026-12-09 09:22 UTC

A read-only production comparison generated every expected UTC candle timestamp for all 43 pairs × 9 dates (2026-11-30 through 2026-12-08) × 3 intervals, then compared distinct persisted `rest_historical` timestamps against that expected set.

- **1,161 / 1,161 cells have the complete expected distinct timestamp set.**
- **0 missing expected timestamps** across the nine-day horizon.
- 705,889 persisted rows versus 705,888 expected timestamp slots: one additional row is a second revision of the same timestamp.
- The extra revision is `bnb_jpy`, 2026-12-08 23:58 UTC, `1min`. Two append-only event records share the timestamp but have different OHLC payloads and received times. This is consistent with the repository's candle revision model: `_build_postgresql_candle_history_statement` uses PostgreSQL `DISTINCT ON (event_timestamp_ms)` ordered by `received_at_ms DESC, event_id DESC`, selecting the latest revision for candle-history reads. It is not a missing-timestamp or duplicate-identity failure. No row was deleted or modified.
- Independently rechecked the last previously empty task: `mona_jpy`, 2026-12-07, `15min` has 96 rows and 96 distinct timestamps, from 00:00 through 23:45 UTC.

This establishes exact distinct timestamp-set coverage for the observed nine-day grid at this snapshot. It does not prove future scheduler fairness or substitute for the versioned checkpoint verifier in PR #224. The production checkpoint table remains absent; PR #224 remains open and unmerged. The five-minute Supabase backfill cron remains active.

The validated code-bearing commit `0e10b2e4c54391b3bd5d253c98ebae43bcd9c361` has seven associated pull-request workflow runs, all completed successfully, including CI run 1499 and Stage 4.2 PostgreSQL Checkpoint Schema Rehearsal run 32. This does not authorize merge or deployment.

No production writes, schema changes, data deletion, scheduler/configuration changes, merges, or deployments were performed.


## Scheduler horizon and cron continuity — 2026-12-09 09:25 UTC

A read-only query of the exact nine-day scheduler-key horizon (43 pairs × 9 dates × 3 intervals) found **1,161 / 1,161 canonical backfill task rows completed**, zero rows with errors, and zero never-started rows. The latest task completion was the `mona_jpy` 2026-12-07 `15min` retry at 09:10:00.687 UTC.

Supabase pg_cron job 1 remains active at `*/5 * * * *`. Its latest 12 recorded invocations (08:30 through 09:25 UTC) all report `succeeded`. This confirms current horizon backlog is zero and the five-minute trigger is continuing. It does **not** constitute a sustained fairness stress test under a non-empty retry backlog; the live horizon currently has no pending tasks to exercise that condition.

No production scheduler, database, or trading settings were changed. PR #224 remains open/unmerged and its production checkpoint table remains absent. Stage 4.2 still requires explicit approval/deployment of the verifier followed by post-deploy checks; do not treat the present clean snapshot as a reason to bypass that gate.


## Stage 4.2 code-path review — 2026-12-09 09:26 UTC

Reviewed the current PR #224 patch for checkpoint verification, retry fairness, and schema rehearsal without merging or deploying.

- Completed tasks are skipped only when a version-1 checkpoint exists and the persisted timestamp membership matches both expected count and SHA-256 digest. Legacy completed tasks without a checkpoint remain pending for source reconciliation.
- Checkpoint reads are batched by at most three pairs; a SQLAlchemy failure in a membership batch causes those tasks to be revalidated rather than treated as verified.
- After source response validation and ingestion, the worker reads back persisted timestamps. It marks the task completed only when the exact expected timestamp set is present; count-only fallback fails closed. The fingerprint is written only after that read-back.
- Pending tasks sort never-attempted work first, then previously attempted work by oldest start timestamp, with stable task-order tie-breaking. The patch also records pending count, never-attempted count, retry-eligible/not-yet-claimable counts, oldest pending age/key, and a bounded key sample. These diagnostics are observational and do not alter the task budget.
- The readiness scanner uses a deterministic rotating batch of four pairs from the sorted history universe per five-minute cycle. For 43 candidates, the batch start advances by four positions each cycle; the sequence spans the full universe rather than repeatedly selecting only the first four. A live backlog stress test is still needed to validate end-to-end fairness under failures and source delays.
- The PostgreSQL schema rehearsal uses a disposable PostgreSQL 16 service and checks RLS, grants, restart/idempotency, and storage growth. It is not a staging/production rehearsal.
- The PR patch review found no reason to change production state during this audit. No merge, deployment, scheduler/configuration change, data write, or deletion was performed. PR #224 remains open/unmerged; explicit merge/deployment approval is still required.


## Post-merge production verification — 2026-12-09 09:36 UTC

This addendum supersedes earlier statements above that PR #224 remained unmerged, that the production checkpoint table was absent, and that production adoption was still pending.

### Deployment and checkpoint schema
- PR #224 was merged to `main` as commit `16dee256cd1cc26487a49277e96cc7896cb45c15`.
- Render deployment `dep-dcchuek9v7es73ao9080` reached **Live** at 09:29:44 UTC for that exact commit. The new instance completed application startup, connected to the Bitbank public stream, and the health endpoint returned HTTP 200.
- Startup preflight explicitly reported `trading_mode=paper` and `live_trading_enabled=False`.
- Production `public.paper_backfill_checkpoints` now exists. PostgreSQL reports RLS enabled, no policies, no SELECT/INSERT/UPDATE/DELETE privileges for `anon` or `authenticated`, and backend `service_role` has the required CRUD privileges. The checkpoint table had zero rows at the 09:36 UTC snapshot. This is consistent with the current horizon having no eligible missing historical tasks; it is not evidence of a failed table initialization.
- No manual DDL or migration was run.

### Exact production candle coverage
- The nine-day grid (2026-11-30 through 2026-12-08; 43 pairs × 3 intervals × 9 dates) has **1,161 / 1,161 complete cells**, zero incomplete cells, and zero overfull cells.
- The grid contains exactly **705,888 / 705,888 expected distinct UTC candle timestamps** (1m 1,440/day; 5m 288/day; 15m 96/day).
- All **43 / 43 pairs** meet the full-history selector thresholds (9,600 × 1m, 1,920 × 5m, 640 × 15m); all 43 have a fresh 1m candle within the five-minute gate at the query snapshot.
- The latest bounded readiness cycles after deployment (09:30 and 09:35 UTC) each scanned four pairs, found zero pairs needing history, zero readiness-query failures, and completed with zero pending/unvisited historical tasks. These are production observations at the stated times, not a guarantee of future availability.

### Scheduler and trading safety
- Supabase pg_cron historical backfill job 1 remains active at `*/5 * * * *`; its 09:30 UTC invocation succeeded, and the 09:35 UTC cycle was accepted and completed successfully in Render logs.
- At the 09:36 UTC snapshot, all 1,617 retained `candle-bf-*` scheduler rows were completed; zero were pending, running, or error.
- The latest persisted autonomous paper-entry decision remained `no_trade` (09:03 UTC); there were zero paper orders, zero fills, and zero open positions. No new paper order/fill/ledger/decision activity was observed after deployment.
- Render startup reports the position-management scheduler and autonomous paper entry enabled, with 15-second position cadence and one-hour entry cadence. This matches the repository's paper scheduler configuration; it is not a live-execution path. `LIVE_TRADING_ENABLED=false` remains enforced.
- Deterministic fairness tests for the deployed 12-task budget passed in the PR's exact-head CI. A production backlog stress observation is unavailable because the current historical horizon has no pending tasks. Do not claim live fairness under a sustained production retry backlog.

### Stage 4.2 disposition
The exact-timestamp checkpoint verifier is merged and deployed, production schema/RLS/grants are verified, the full current nine-day candle grid is exact, the 43-pair history/freshness gates pass, and the bounded production cron cycles are healthy. The only outstanding evidence limitation is sustained fairness under a non-empty production backlog; the equivalent deterministic CI stress tests pass. Historical pair-specific listing/retention boundaries remain undocumented by the reviewed Bitbank public documentation, but no current coverage cell is missing and no permanent-unavailability classification is introduced.

No production source rows were deleted, no archive export was performed, no cron cadence/budget was changed, and no live-trading setting was enabled.
