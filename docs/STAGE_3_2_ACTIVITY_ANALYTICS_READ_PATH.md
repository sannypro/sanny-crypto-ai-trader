# Stage 3.2 — Paper Activity Analytics Read-Path Optimization

## Scope

This change optimizes the private `GET /api/v1/paper/activity` repository read path. It does not change the API response shape, dashboard polling interval, authentication, sampled-data limits, or paper-trading behavior.

## Existing read path

The endpoint performs:

1. One bounded query for recent decision explanations.
2. Seven analytics queries for all-time aggregates and bounded sample details.
3. The same seven analytics queries again for the current local calendar day.
4. Five ledger-summary queries for account, order, fill, realized-exit, and open-lot data.

Static source count: 20 repository SELECT statements per request.

## Optimized read path

The analytics method now shares the all-time and local-day calculations across six audit queries:

1. All-time and today decision totals.
2. All-time and today state counts.
3. All-time and today selected-strategy counts.
4. All-time and today order/fill linkage counts.
5. All-time and today scanner/evaluation sums.
6. One bounded newest all-time audit sample.

The local-day sample is derived from the newest all-time sample. This is equivalent to a separate newest-today query for the same limit:

- If today's population is at least the sample limit, the newest all-time rows are all from today and are exactly the newest today's rows.
- If today's population is smaller than the limit, every today's row is included in the newest all-time sample, followed only by older rows.

The existing sample limit, ordering (generated timestamp descending, then audit ID descending), reason aggregation, Gemini model/fallback aggregation, and completeness flags are retained.

The ledger summary remains five queries. Including the recent-decision list query, the endpoint's static source estimate becomes 12 SELECT statements (1 + 6 + 5), down from 20 — a 40% reduction in repository SELECT count.

## Correctness coverage

- Regression test asserts the analytics call plus ledger summary uses 11 SELECTs (six audit analytics + five ledger summary).
- Existing analytics assertions continue to verify model/fallback counts, strategy counts, state counts, rates, and bounded-sample behavior.
- A new boundary test verifies that a smaller today's population is fully represented in the all-time sample and that today's sample-completeness flag remains accurate.

## Limitations and safety

- These are static source-level query counts, not measured production latency, Supabase egress, or database workload.
- No production database was queried or modified for this change.
- No schema, index, cache, connection-pool, timeout, dashboard polling, API payload, or trading-mode changes are included.
- Existing GET risk-session side effects elsewhere in the performance endpoint are out of scope and unchanged.


## Shadow-trade analytics follow-up

The same dashboard inventory found that `GET /api/v1/paper/shadow-trades` runs one bounded item-list query plus five analytics statements: overall aggregates and by-stage aggregates for all-time, the same two statements for the trailing seven days, and one bounded reason/pair sample.

The analytics method now combines each period's overall aggregate and by-stage grouping into one SQL statement using an overall aggregate CTE left-joined to a by-stage aggregate CTE. The left join preserves the empty-table behavior by returning the overall zero row even when no stage groups exist. The bounded sample remains a separate statement.

Static source-level analytics SELECT count: 5 to 3. Including the bounded recent item list, the endpoint estimate becomes 4 statements rather than 6. A regression test asserts three analytics statements and verifies populated and empty scopes. This reduces SQL statement round trips; it does not by itself prove lower database CPU, bytes, egress, or latency because the CTEs still aggregate the underlying rows.

## Revised dashboard repository-query inventory

Using the source-level inventory for all five 30-second dashboard resources, and correcting the shadow endpoint's original analytics count to five statements, the estimated totals are:

| Resource | Before | After Stage 3.2 changes |
|---|---:|---:|
| Activity | 20 | 12 |
| Shadow trades | 6 | 4 |
| Portfolio | 6 | 6 |
| Performance | 16 | 11 |
| Scheduler | 2 | 2 |
| **Total** | **50** | **35** |

This is a static count of repository SELECT statements before credential lookups. It is a 30% reduction in the source-level statement count (15 fewer statements per complete five-resource refresh), not a measured production request count, database workload, latency, or Supabase egress result. The performance reduction depends on the separate narrow valuation-read change in PR #187; this PR's code changes cover activity and shadow analytics only.
