# Stage 3.2 — Locked Risk Snapshot Read Consolidation

## Scope

The paper risk snapshot read path obtains the account cash balance under a row lock, then reads the account's open positions. Both reads are part of the same transaction and are used to calculate marked equity before initializing or reading the daily risk session.

## Change

The account and open-position reads are now one LEFT OUTER JOIN statement:

- The account remains the preserved/left side, so an initialized account with no open positions still returns one row.
- The statement selects only cash balance, pair, and quantity.
- The statement uses `FOR UPDATE OF paper_accounts` on PostgreSQL. This preserves the existing account-row serialization used by paper fills while explicitly avoiding new locks on position rows.
- SQLite omits the unsupported row-lock clause, as before.

The remaining daily risk session insert-if-absent, session-row lock/read, trades-today count, and recent realized-exit sample are unchanged. Mark validation, equity arithmetic, consecutive-loss calculation, and returned model are unchanged.

## Static query-count impact

- Risk snapshot: 5 → 4 SELECT statements.
- Performance endpoint: 15 → 14 repository SELECT statements on main's current implementation.
- If PR #187's narrow valuation read and PR #190's summary consolidation are also applied, performance endpoint savings are additive; if PR #188's activity/shadow changes are applied too, the dashboard-wide static estimate falls by one more statement from the relevant combined baseline.

These are source-level statement counts only, not measured latency, CPU, result bytes, or Supabase egress.

## Correctness and locking coverage

- SQLite regression test checks both no-open-position and open-position cases and asserts four SELECT statements while verifying marked equity, cash, exposure, trades-today, and open pair list.
- PostgreSQL 16 integration test verifies the joined query emits `FOR UPDATE OF paper_accounts`, retains the LEFT OUTER JOIN, and returns correct values for empty and populated inventory.
- The account row lock is preserved and remains the serialization point shared with `record_fill`. No additional position-row locks are introduced.

## Safety

No production database access or writes, schema/index/cache/pool changes, API payload changes, dashboard polling changes, or trading-mode changes. No deployment or merge.
