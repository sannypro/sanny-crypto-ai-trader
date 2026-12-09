# Stage 3.2 — Dashboard Read-Path Design and Safe Optimization Plan

**Status:** source audit and design only; no production behavior changed  
**Base:** `main` at the Stage 2.39 production-safe query optimization commit  
**Scope:** authenticated paper dashboard's five recurring read endpoints  
**Safety:** no production database access, DDL, migrations, cache changes, API contract changes, or trading changes in this stage

## 1. Objective

Establish a source-level SQL baseline for the dashboard's recurring 30-second refresh and identify optimizations that can be validated without changing authentication, freshness, risk accounting, or partial-failure behavior.

This is a static source audit, not a measured production baseline. Runtime telemetry is not deployed yet. SQL statement counts below are derived from explicit SQLAlchemy `connection.execute(...)` calls in the repository methods and their direct nested calls. They do not estimate database execution time, rows scanned, network round trips under driver batching, or Supabase egress bytes.

## 2. Dashboard refresh surface

The dashboard issues five authenticated same-origin requests in parallel every 30 seconds while visible:

| Endpoint | Dashboard limit / behavior | Repository path |
|---|---|---|
| `GET /paper/activity?limit=100` | Decision history and analytics | Recent decision list + decision analytics |
| `GET /paper/shadow-trades?limit=100` | Shadow outcomes and analytics | Recent shadow list + shadow analytics |
| `GET /paper/portfolio?limit=20` | Account, positions and recent ledger history | Portfolio snapshot |
| `GET /paper/performance` | Valuation, risk and account performance | Portfolio snapshot + risk snapshot + ledger summary |
| `GET /paper/scheduler` | Scheduler and shared lease status | Lease lookup + scheduler job lookup |

Preserve:
- 30-second cadence until measurements justify a change;
- pause while the browser tab is hidden and immediate refresh on visibility return;
- `Promise.allSettled` partial-failure behavior;
- same-origin credentials and private dashboard authentication;
- fresh ticker validation for open-position valuation;
- existing daily risk-session semantics;
- paper-only trading safety.

## 3. Static SQL statement inventory

### Per endpoint

| Endpoint | Repository SQL breakdown | Repository SQL statements |
|---|---|---:|
| Activity | Recent decisions 1; decision analytics 7 per period × 2 periods; nested ledger summary 5 | **20** |
| Shadow trades | Recent shadow rows 1; shadow analytics 3 | **4** |
| Portfolio | Account, positions, controls, orders, fills, ledger entries | **6** |
| Performance | Nested portfolio snapshot 6; risk snapshot 5; ledger summary 5 | **16** |
| Scheduler | Shared lease 1; autonomous-entry job 1 | **2** |
| **Total** | | **48** |

Every endpoint performs one dashboard credential lookup, giving an estimated **53 SQL statements per complete five-endpoint refresh** (48 endpoint statements + 5 credential reads). This excludes one-time credential-table initialization on a fresh process, which may execute DDL before the credential lookup. The 53 figure is a static call-path estimate, not a measured request count or database egress metric.

### Important nested-call details

- Decision analytics executes its 7-statement aggregate/sample routine twice (all-time and today), then calls the 5-statement performance ledger summary to provide account-level realized outcomes.
- Shadow analytics uses two aggregate-scope queries and one bounded recent sample query.
- Performance calls portfolio snapshot with `limit=1`, but the snapshot method still reads account, positions, position controls, orders, fills, and ledger entries.
- Risk snapshot executes five SQL statements and runs inside `engine.begin()`. It locks the account row, validates current open-position marks, creates the daily risk session if absent, reads that session under lock, and reads today's order count and recent exits.
- Scheduler status performs two independent shared-state reads.

## 4. Findings and optimization candidates

### A. Duplicate portfolio snapshot work — strongest candidate, but preserve partial failures

The dashboard requests a portfolio snapshot (6 SQL statements) and performance independently requests another portfolio snapshot (also 6). The performance service uses the second snapshot's open positions for ticker validation and valuation; it does not use its recent orders, fills, or ledger-entry history.

A combined response or shared valuation read could avoid the second snapshot. However, simply replacing the two requests with one combined endpoint would weaken current `Promise.allSettled` behavior: a failure in one combined handler could hide otherwise successful portfolio or performance data.

**Design direction:** first consider a narrowly scoped repository method for the performance valuation inputs (account + open positions, and only any required controls), then measure it against the existing 6-query snapshot. Keep the existing portfolio and performance HTTP endpoints independent until the dashboard's partial-failure UX has an explicitly tested replacement. Do not add cross-request caching as a shortcut.

### B. Activity analytics — high SQL count, complex semantics

The activity endpoint has the largest SQL statement count (20). The nested all-time/today aggregate routine repeats a fixed set of count, grouping, linkage and sampled-row queries for two periods. The account-level ledger summary is also repeated by the performance endpoint during the same dashboard refresh.

**Design direction:** use an isolated PostgreSQL fixture to test a single-query or fewer-query aggregate formulation for one period at a time. Require exact output equivalence for all returned fields, including sample completeness flags, date boundaries, JSON extraction behavior, and account-level realized outcome labeling. Do not introduce a shared cache until freshness and invalidation rules are specified.

### C. GET performance has a write/lock side effect

Although `GET /paper/performance` is presented as a read endpoint, its risk snapshot path uses a transaction, locks the paper account row, and inserts the daily risk-session row when the session does not yet exist. This appears to be intentional risk-session initialization and must not be silently removed or moved.

**Design direction:** retain this behavior during read-path optimization. Any future change must separately specify when daily risk sessions are initialized and prove that concurrent requests still create exactly one valid session and preserve the day-start equity anchor.

### D. Shadow analytics — lower SQL count, but aggregate scans may still matter

The endpoint has four repository SQL statements, including all-time and trailing-seven-day aggregate queries plus a bounded recent sample. Statement count alone does not establish cost; the aggregate queries may scan many historical rows.

**Design direction:** use query plans and isolated synthetic datasets before proposing indexes or retention/aggregation changes. Keep the sample-coverage metadata exact.

### E. Scheduler status — small read footprint

Two indexed key lookups are made for lease and job state. There is no current evidence that this endpoint is a material egress contributor. Do not optimize it ahead of higher-volume or higher-scan paths without telemetry.

## 5. Safe implementation sequence

1. **Telemetry integration prerequisite:** integrate and deploy the privacy-safe request telemetry only after its PR is reviewed, CI is green on its latest head, and the user authorizes merge/deploy. Until then, do not claim production request counts, latency, or response bytes are known.
2. **Isolated fixture baseline:** seed synthetic paper ledger, decision audit, and shadow outcome rows in isolated PostgreSQL only. Capture statement counts, EXPLAIN (ANALYZE, BUFFERS), response equivalence, and representative data volumes.
3. **Performance valuation read:** prototype a narrowly scoped read method that avoids fetching recent order/fill/ledger history when performance only needs account and open positions. Test zero, one, and multiple open positions, stale/missing/future ticker marks, and risk-session first-read/concurrency behavior.
4. **Activity analytics prototype:** optimize one period's aggregation in isolation, then test all-time and local-day boundary equivalence, JSON extraction, sampled reason ordering, and coverage flags.
5. **Dashboard behavior tests:** retain five independent failure surfaces or explicitly test an alternative that preserves the current partial success rendering, hidden-tab pause, visibility refresh, authentication and private response handling.
6. **Evidence review:** compare isolated SQL plans and later production telemetry before deciding whether any change should ship. Do not infer egress reduction from statement-count reduction alone.

## 6. Acceptance criteria before production rollout

- No change to paper/live trading configuration or order execution paths.
- No production DDL, schema/index changes, data backfills, or data copies as part of this design stage.
- No weakening of dashboard authentication or same-origin credential handling.
- Exact response-model equivalence for any optimized repository method.
- Fresh ticker mark validation remains mandatory for every open position.
- Daily risk-session creation, locking, and day-start equity semantics remain correct under concurrent requests.
- Activity and shadow sample completeness/coverage fields remain truthful.
- Dashboard partial failures remain independently renderable.
- Isolated benchmark demonstrates a repeatable improvement with query plans and representative synthetic history.
- Latest CI passes before any merge; production rollout requires explicit approval.

## 7. Current decision

**No implementation change is authorized by this design note.** The next safe implementation candidate is the performance valuation read-path prototype, isolated from production and benchmarked against the current portfolio snapshot. Activity aggregation is the next candidate after its output-equivalence fixture is in place.

Stage 3.1 privacy-safe telemetry remains in its separate draft PR and is not deployed. This document does not claim live telemetry or production baseline measurements.
