# Phase 6.12.2 — Ledger-Derived Performance Reconciliation

Date: 2026-12-04 (UTC)
Status: Verified

## Scope

This step adds regression coverage for partial paper exits and realized losing exits. It does not change production trading, sizing, execution, scheduling, or database code. All fills in these tests use the local SQLite paper ledger; no exchange order is submitted.

## Partial-exit reconciliation

Test setup:
- Initial virtual cash: JPY 100,000
- BUY: 0.001 BTC at JPY 10,000,000; fee JPY 10
- Partial SELL: 0.0006 BTC at JPY 10,500,000; fee JPY 6.3
- Remaining position: 0.0004 BTC, marked at JPY 10,500,000

Expected ledger-derived report:
- Cash balance: JPY 96,283.7
- Marked remaining position: JPY 4,200
- Unrealized P&L on remaining quantity: JPY 196
- Realized P&L on the partial exit: JPY 287.7
- Equity and total P&L: JPY 100,483.7 and JPY 483.7
- Fees: JPY 16.3
- One realized exit and one open position

The assertions ensure the remaining position retains its fee-inclusive cost basis after the partial sale.

## Losing-exit reconciliation

Test setup:
- Initial virtual cash: JPY 100,000
- BUY: 0.001 BTC at JPY 10,000,000; fee JPY 10
- Full SELL: 0.001 BTC at JPY 9,500,000; fee JPY 9.5

Expected ledger-derived report:
- Cash and equity: JPY 99,480.5
- Realized and total P&L: -JPY 519.5
- Fees: JPY 19.5
- Gross loss: JPY 519.5; gross profit: JPY 0
- Profit factor: 0; win rate: 0%; no open position

## Verification

- GitHub Actions CI run #238: success.
- Ruff: all checks passed.
- Pytest: 222 passed.
- Existing coverage remains in place for open-position marks, fee-inclusive profitable exits, stale marks, and a zero-trade flat account.

SQLite's numeric adapter may return tiny binary floating representation differences for fractional JPY values. The new fractional-money assertions therefore use a tolerance below JPY 0.000001. This is test comparison tolerance only; it does not modify production ledger values or round actual trading amounts.

## Live paper account check

Read-only Supabase snapshot after the test changes:
- Initial and current virtual cash: JPY 100,000
- Orders: 0
- Fills: 0
- Open positions: 0
- Decision audits: 0
- Last autonomous entry state: no_trade, with no recorded error

No simulated profit or live trade is claimed. The one-hour auto-entry cadence and all risk gates are unchanged; the five-minute GitHub Actions runner cadence only determines how often the paper runner is invoked.

## Safety

TRADING_MODE remains paper and LIVE_TRADING_ENABLED remains false. No real-money order path, forced trade, or live exchange credential was added.
