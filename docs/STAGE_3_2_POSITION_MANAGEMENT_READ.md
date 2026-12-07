# Stage 3.2 — Position Management Read Consolidation

## Scope

The periodic paper position manager calls `get_open_positions_for_management()` on every management pass. That method previously fetched open positions and persisted exit controls in two separate SELECT statements, then joined them in Python.

## Change

The repository now selects open positions and their matching exit-control fields with one LEFT OUTER JOIN on `(account_id, pair)`.

- The open-position table remains the preserved side, so positions without controls are still returned.
- Only control fields consumed by `PaperPositionResponse` are selected.
- The previous Python mapping/merge is replaced by direct model construction from the joined row.
- Pair ordering, positive-quantity filtering, account scoping, inactive/missing-control defaults, and fail-closed behavior in the manager remain unchanged.

## Static query-count impact

- `get_open_positions_for_management()`: 2 → 1 SELECT statements per scheduler management pass.
- This is a recurring scheduler-path saving, separate from the dashboard's five-resource polling inventory.
- No claim is made about measured database CPU, network bytes, scheduler latency, or Supabase egress.

## Correctness coverage

A SQLite regression test creates:
- one open BTC position with persisted stop/target/trailing controls; and
- one open ETH position without persisted controls.

It asserts one SELECT, correct pair ordering, intact control values, and fail-closed defaults for the position without controls.

## Safety

No production database access or writes, schema/index/cache/pool changes, lock/lease semantics, position management decisions, exchange order behavior, API payloads, dashboard polling, or trading-mode changes. No deployment or merge.
