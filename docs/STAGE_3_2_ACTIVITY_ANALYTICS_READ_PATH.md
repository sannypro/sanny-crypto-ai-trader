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
