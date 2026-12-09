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
