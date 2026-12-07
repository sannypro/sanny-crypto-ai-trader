# Stage 3.2 — Performance Summary Read Consolidation

## Scope

The paper performance endpoint calls `get_performance_ledger_summary()` after its valuation and risk reads. This change combines the paper account metadata read and grouped order counts into one SQL statement.

## Change

Before this change, the summary method performed five SELECT statements:

1. Read initial and current cash from `paper_accounts`.
2. Group `paper_orders` by side.
3. Read fill side, notional and fees.
4. Read realized-exit allocations and their originating order metadata.
5. Read remaining FIFO lots and their originating order metadata.

The first two reads are now combined. A grouped order-count CTE is left-joined to the requested account row. The outer join preserves the account row when there are no orders, and returns one row per order side when orders exist. The Python aggregation reconstructs the same order-count mapping and account cash values.

The fill read is also aggregated in SQL by side: fill count, total notional, and total fees are returned as at most one row per side instead of one row per historical fill. The Python layer still computes the same BUY/SELL turnover, total fill count, and total fees from those grouped values. The exit-allocation, FIFO-lot, strategy-attribution, and profit-factor calculations are unchanged.

## Static query-count impact

- `get_performance_ledger_summary()`: 5 → 4 SELECT statements.
- The fill aggregate now returns at most one row per side (normally two) instead of returning every historical fill row; this reduces result-row transfer and Python-side iteration as fill history grows.
- On the current main-branch implementation, this removes one repository SELECT from the performance endpoint (16 → 15 by the existing source inventory).
- If the separate valuation-read proposal in PR #187 is also applied, the performance endpoint estimate becomes 10 rather than 11.
- If PR #188's activity and shadow-trade changes are also applied, the five dashboard resources are estimated at 34 rather than the corrected original baseline of 50 statements per complete refresh.

These are static source-level statement counts. The CTE combines a round trip but does not prove less data scanned, database CPU, network traffic, latency, or Supabase egress.

## Correctness coverage

A regression test checks both an account with no orders and an account with BUY and SELL orders. It asserts four SELECT statements in both states, verifies that fill count/notional/fee are aggregated by side in SQL, and checks initial cash, total order count, side-specific counts, fill count, and total fees. Existing performance tests continue to verify realized PnL, FIFO allocation, open inventory, strategy attribution, and mark freshness.

## Safety

- No production Supabase data was queried or modified for this code change.
- No schema, index, cache, connection pool, risk-session locking, API response, dashboard polling, or trading-mode change.
- No live trading, broker, or exchange order behavior is involved.
- This is a standalone proposal based on main; PR #187 and PR #188 are separate proposals.
