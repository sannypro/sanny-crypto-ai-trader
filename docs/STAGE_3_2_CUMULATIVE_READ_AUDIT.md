# Stage 3.2 — Cumulative Dashboard Read-Path Audit

## Executive summary

A source-level audit of the current dashboard's five polled resources gives an initial baseline of approximately 50 repository SELECT statements per complete refresh. Stage 3.2 has been integrated, validated, and merged into `main` through PR [#204](https://github.com/sannypro/sanny-crypto-ai-trader/pull/204). The static estimate for the combined changes remains approximately 31 SELECT statements (19 fewer, or 38%).

This is a static call-site/query-count estimate only. It is not a measurement of production latency, database CPU, transferred bytes, connection occupancy, or Supabase egress. The figures are static source-level counts from the combined integration branch; they do not measure production behavior or Supabase egress.

## Dashboard refresh inventory

| Dashboard resource | Baseline SELECTs | Integrated SELECTs | Source PR |
|---|---:|---:|---|
| Activity | 20 | 12 | #188 |
| Shadow trades | 6 | 4 | #188 |
| Portfolio | 6 | 5 | #193 |
| Performance | 16 | 9 | #187, #190, #191 |
| Scheduler | 2 | 1 | #194 |
| **Total** | **50** | **31** | |

The performance endpoint's proposed 9 SELECTs are composed of:
- valuation positions: 6 → 1 (#187);
- performance ledger summary: 5 → 4 (#190);
- risk snapshot: 5 → 4 (#191).

The activity endpoint combines all-time and current-day aggregates and reuses one bounded sample. Shadow analytics combine overall and per-stage aggregates for each time window. Portfolio joins open positions to matching controls. Scheduler status reads lease and job checkpoint in one statement.

## Additional non-dashboard path

PR #192 separately combines the paper position-management read of open positions and exit controls from two SELECT statements to one. This worker path is not part of the five-resource dashboard refresh total above and is therefore excluded from the 50 → 31 calculation.

## Integration and merge sequencing risks

The source PRs were integrated sequentially on the isolated `integration/stage-3-2-read-path` branch through temporary integration PRs. The combined tree was validated through PR #204 and merged into `main` as merge commit `725b28a903957f08d9f813f2cd2e1099f90b38dc`. This was a code merge only; it did not authorize or perform a Render deployment or production database change.

Several branches modify shared files:
- `src/sanny_crypto/paper/storage.py` is changed by PRs #187, #188, #190, #191, #192, #193, and #194.
- `tests/test_paper_ledger.py` is changed by PRs #191, #192, and #193.
- `tests/test_paper_performance.py` is changed by PRs #187 and #190.

Integration review resolved the overlapping test insertion from #187 and #190, preserved both regression tests, and updated the combined portfolio SELECT expectation from 6 to 5 after #193. The final integration diff was reviewed before merge.

## Correctness and safety boundaries

- Preserve dashboard API response schemas, ordering, limits, partial-failure behavior, and private-data authentication boundaries.
- Preserve account-row locking in risk snapshots; PR #191 explicitly retains `FOR UPDATE OF paper_accounts`.
- Preserve scheduler lease/job state transitions; PR #194 changes only the read path.
- Preserve positions without controls through LEFT OUTER JOIN semantics in PRs #192 and #193.
- Keep PostgreSQL-specific integration tests isolated in ephemeral PostgreSQL 16 service containers.
- No production database writes, schema/index changes, cache/pool changes, trading-mode changes, or deployments are authorized by this audit.

## Evidence status

The individual source PR checks passed at their respective heads. The combined integration validation on PR #204 passed all seven checks: main CI/pytest, PostgreSQL performance summary, PostgreSQL analytics, PostgreSQL risk snapshot, dashboard build, GitGuardian, and reachable Git-history scan. After merge, the `main` push workflows also completed successfully: CI (including Ruff and pytest) and dashboard Tailwind build. Merge commit: `725b28a903957f08d9f813f2cd2e1099f90b38dc`.

## Next verification step

Stage 3.2 code integration and CI validation are complete. The static 50 → 31 SELECT estimate is not a measured Supabase egress reduction. Before claiming production impact, separately capture comparable endpoint request counts, response sizes, and Supabase Usage data. Render deployment and production database changes remain separate actions requiring explicit authorization.
