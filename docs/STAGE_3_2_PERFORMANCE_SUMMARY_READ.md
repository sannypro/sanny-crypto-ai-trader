# Stage 3.2 — Performance Summary Read Consolidation

## Scope

The paper performance endpoint calls `get_performance_ledger_summary()` after its narrow open-position valuation read and risk snapshot. This change combines the paper account metadata read and grouped order counts into one SQL statement.

## Change

Before this change, the summary method performed five SELECT statements:

1. Read initial and current cash from `paper_accounts`.
2. Group `paper_orders` by side.
3. Read fill side, notional and fees.
4. Read realized-exit allocations and their originating order metadata.
5. Read remaining FIFO lots and their originating order metadata.

The first two reads are now combined. A grouped order-count CTE is left-joined to the requested account row. The outer join preserves the account row when there are no orders, and returns one row per order side when orders exist. The Python aggregation reconstructs the same order-count mapping and account cash values.

The change does not alter the exit-allocation, FIFO-lot, fill, fee, strategy-attribution, or profit-factor calculations.

## Static query-count impact

- `get_performance_ledger_summary()`: 5 → 4 SELECT statements.
- With the separate narrow valuation read in PR #187, the performance endpoint estimate becomes 10 rather than 11 repository SELECT statements.
- Combined with the activity and shadow-trade reductions proposed in PR #188, the five dashboard resources are estimated at 34 rather than 35 statements per full refresh, and 34 rather than the original corrected baseline of 50.

These are static source-level statement counts. The CTE combines a round trip but does not prove less data scanned, database CPU, network traffic, latency, or Supabase egress.

## Correctness coverage

A regression test checks both an account with no orders and an account with BUY and SELL orders. It asserts four SELECT statements in both cases and verifies initial cash, total order count, side-specific counts, fill count, and total fees. The existing performance report tests continue to verify realized PnL, FIFO allocation, open inventory, strategy attribution, and mark freshness.

## Safety

- No production Supabase data was queried or modified.
- No schema, index, cache, connection pool, risk-session locking, API response, dashboard polling, or trading-mode change.
- No live trading, broker, or exchange order behavior is involved.
- This branch is based on the separate valuation-read proposal in PR #187 and should be reviewed after that prerequisite.
