# Stage 3.2 — Portfolio Position Read Consolidation

## Scope

The paper portfolio snapshot returns open positions with persisted stop, target, trailing-stop, and sizing controls. Previously, it fetched open positions and all account position controls in separate SELECT statements and merged them in Python.

## Change

The portfolio read now fetches open positions and matching control fields in one LEFT OUTER JOIN on `(account_id, pair)`.

- Open positions remain the preserved side, so positions without controls are retained.
- Only control fields consumed by `PaperPositionResponse` are selected.
- Account scoping, positive-quantity filtering, pair ordering, and missing-control defaults are preserved.
- Orders, fills, ledger-entry limits, response shape, and account read remain unchanged.

## Static query-count impact

- `get_portfolio_snapshot(limit=...)`: 6 → 5 SELECT statements.
- This is a source-level statement count, not a measurement of database latency, bytes, CPU, or Supabase egress.

## Correctness coverage

A SQLite regression test creates one controlled BTC position and one position without controls. It asserts:
- exactly five SELECT statements for the snapshot;
- the position/control LEFT OUTER JOIN;
- correct pair ordering and control values;
- preservation of a position without controls and its inactive defaults; and
- unchanged account cash.

## Safety

No production database access or writes, schema/index/cache/pool changes, scheduler/risk locking changes, API response changes, dashboard polling changes, or trading-mode changes. No deployment or merge.
