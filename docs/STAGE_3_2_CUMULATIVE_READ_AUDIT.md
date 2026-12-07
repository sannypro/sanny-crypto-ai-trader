# Stage 3.2 — Cumulative Dashboard Read-Path Audit

## Executive summary

A source-level audit of the current dashboard's five polled resources gives an initial baseline of approximately 50 repository SELECT statements per complete refresh. The independently drafted Stage 3.2 changes propose reducing this to approximately 31 SELECT statements (19 fewer, or 38%).

This is a static call-site/query-count estimate only. It is not a measurement of production latency, database CPU, transferred bytes, connection occupancy, or Supabase egress. The figures assume all listed draft PR changes are integrated without semantic changes.

## Dashboard refresh inventory

| Dashboard resource | Baseline SELECTs | Proposed SELECTs | Draft PR |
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

All these PRs are currently separate drafts based on the same main commit. They have not been merged or deployed.

Several branches modify shared files:
- `src/sanny_crypto/paper/storage.py` is changed by PRs #187, #188, #190, #191, #192, #193, and #194.
- `tests/test_paper_ledger.py` is changed by PRs #191, #192, and #193.
- `tests/test_paper_performance.py` is changed by PRs #187 and #190.

Although the code paths are intended to be distinct, same-file edits and test insertion points require an integration review. Specifically, PRs #187 and #190 both insert tests at the top of `tests/test_paper_performance.py`, so that test file may need a manual conflict resolution. PR #187 also asserts that a portfolio snapshot performs 6 SELECTs; after PR #193 is applied, that expectation must become 5 in the combined integration test tree. This is an expected cross-PR test adjustment, not a reason to change PR #187's standalone test. Do not merge all branches blindly. Integrate one change at a time onto a temporary integration branch, resolve only mechanical conflicts, run the full suite and PostgreSQL 16 isolated tests, inspect the resulting diff, and then update the draft PRs. Keep main untouched until explicit approval.

## Correctness and safety boundaries

- Preserve dashboard API response schemas, ordering, limits, partial-failure behavior, and private-data authentication boundaries.
- Preserve account-row locking in risk snapshots; PR #191 explicitly retains `FOR UPDATE OF paper_accounts`.
- Preserve scheduler lease/job state transitions; PR #194 changes only the read path.
- Preserve positions without controls through LEFT OUTER JOIN semantics in PRs #192 and #193.
- Keep PostgreSQL-specific integration tests isolated in ephemeral PostgreSQL 16 service containers.
- No production database writes, schema/index changes, cache/pool changes, trading-mode changes, or deployments are authorized by this audit.

## Evidence status

The latest CI workflow runs for PRs #187, #188, #190, #191, #192, #193, and #194 were checked and completed successfully at their respective current heads. This does not mean their combined integration has been tested. Each PR remains Draft and unmerged.

## Next verification step

Create a temporary integration branch from the current main commit and apply the reviewed PR changes in dependency order. Run the complete CI suite and all isolated PostgreSQL 16 tests against that combined tree. Do not merge or deploy without explicit approval.
