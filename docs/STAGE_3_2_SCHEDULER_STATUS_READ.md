# Stage 3.2 — Scheduler Status Read Consolidation

## Scope

The paper position scheduler's status endpoint needs two persisted values: the shared worker lease and the autonomous paper-entry job checkpoint. Previously, `PaperPositionScheduler.status()` read these in two sequential repository calls.

## Change

A new repository method, `get_scheduler_status_snapshot()`, reads both records in one SELECT statement using two LEFT OUTER JOINs from a one-row seed, each keyed by its existing primary key. The scheduler status builder consumes that combined snapshot.

- Lease and job remain independently optional; a missing row maps to `None`.
- Existing field names and status response values are preserved.
- No lease acquisition, renewal, release, scheduler-job claim, or locking code is changed.
- The query is read-only and uses no schema changes.

## Static query-count impact

- Scheduler status persisted reads: 2 → 1 SELECT statement per status refresh.
- This reduces one database round-trip, not necessarily the number of underlying index lookups.
- This is a source-level query count, not a measured latency, CPU, bytes, or Supabase egress result.

## Correctness coverage

A SQLite regression test creates both a worker lease and a scheduler job, asserts the combined method issues exactly one SELECT, checks the returned owner/expiry and job checkpoint values, and verifies that missing lease/job rows both return `None`.

## Safety

No production database access or writes, schema/index/cache/pool changes, scheduler lease or job state transition changes, API response shape changes, dashboard polling changes, or trading-mode changes. No deployment or merge.
