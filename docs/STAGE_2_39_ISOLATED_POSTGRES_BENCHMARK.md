# Stage 2.39 — isolated PostgreSQL benchmark

## Purpose

Reproduce the Stage 2.39 readiness-query timestamp-parsing comparison without
using the production Supabase project, a Supabase development branch, production
data, or production credentials.

## How to run

GitHub only accepts `workflow_dispatch` for a workflow file that exists on the
repository's default branch. This workflow is currently introduced by PR #183,
so it cannot be manually dispatched while it exists only on the PR branch.
After this PR is reviewed and merged to `main`, open **Actions → Isolated
PostgreSQL Readiness Benchmark**, select the desired branch, and click
**Run workflow**.

Keep the default `rows_per_interval=500` (allowed range: 50–5000). Review the
job log's JSON output and require `status=PASS` and
`result_equivalence=exact`.

The workflow starts a disposable PostgreSQL 16 service container on a standard
GitHub-hosted `ubuntu-latest` runner. It seeds deterministic synthetic candles
for 43 pairs and all three readiness intervals, with two revisions per timestamp;
payload timestamps are canonical positive integer strings matching the indexed
timestamp. The fixture is created and destroyed with the runner. No GitHub
secrets are needed.

## Comparison method

- Baseline: regex validation and bigint cast of `payload->>'timestamp'`.
- Candidate: use indexed `event_timestamp_ms` as the canonical timestamp and
  preserve payload integrity with exact text equality.
- Both variants use the same fixture, partial expression index, pair, required
  counts, selected-row/deduplication logic, numeric validation, and closed-candle
  checks.
- Two warm-up executions and seven measured executions per variant.
- Exact output equivalence is mandatory for this canonical synthetic fixture;
  median client-side elapsed time and `EXPLAIN (ANALYZE, BUFFERS)` plans are
  emitted for both variants.

## Interpretation and safety

The fixture does not cover malformed, non-canonical, negative, or leading-zero
timestamp strings. Because the baseline parses integer text while the candidate
requires exact text equality with the indexed timestamp, this benchmark proves
equivalence only for the documented canonical fixture—not for every possible
historical payload. This is a comparative, isolated PostgreSQL benchmark. Its
timings are not a prediction of Supabase latency: the hosted runner's CPU, cache,
storage, and concurrency differ from production. Use the result to check
query-shape behavior and relative performance under a repeatable synthetic
workload, not to claim a production percentage improvement.

The workflow is manually triggered only. It does not run on pushes or pull
requests, does not deploy to Render, does not connect to Supabase, and does not
change trading mode, application code paths, database schema, or production data.
