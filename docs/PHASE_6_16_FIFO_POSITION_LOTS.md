# Phase 6.16 — FIFO Position Lots and Strategy-Level Realized P&L

## Problem

The prior paper ledger stored one aggregate position per account/pair and one entry-order reference. When a second strategy bought the same pair before the first position was closed, that aggregate reference could cause later realized P&L to be attributed to the wrong strategy.

## Implementation

- Each paper BUY creates its own persistent position lot with the entry order, remaining quantity, fee-inclusive remaining cost basis and opening timestamp.
- Each paper SELL consumes open lots in FIFO order inside the same database transaction as the order, fill, cash and aggregate-position updates.
- Sell fees and realized proceeds are allocated across the consumed lots. A single sell order may therefore create multiple realized-exit allocation rows.
- Account-level performance re-aggregates allocation rows by sell order, so exit counts still represent actual SELL fills.
- Strategy-level performance re-aggregates by strategy and sell order, so one sell touching multiple lots of the same strategy counts as one strategy exit.
- Position/lot quantity mismatches fail closed with a reconciliation error instead of writing a misleading performance result.

## Existing-data migration

- The new internal `paper_position_lots` table is created through the normal metadata initializer, which enables PostgreSQL row-level security. Direct Data API privileges for `anon`, `authenticated` and `PUBLIC` are revoked.
- Existing open aggregate positions are backfilled as one legacy lot using their persisted quantity and cost basis. The old entry reference is deliberately not trusted, so later exits from those legacy positions remain unattributed.
- Pre-lot realized-exit rows have no sell-order reference and remain visible in account-level P&L, but are not retrospectively assigned to a strategy.
- SQLite legacy databases receive the missing nullable reference columns through guarded schema inspection; PostgreSQL uses `ADD COLUMN IF NOT EXISTS`.

## Scope and safety

This phase changes paper-ledger accounting and reporting only. It does not change the market universe, strategy selection, AI providers, trading cadence, risk limits, starting balance or scheduler. No exchange private API, signed live order, leverage or real-money execution is added. Keep `TRADING_MODE=paper` and `LIVE_TRADING_ENABLED=false`.

## Verification gates

1. FIFO partial exits across two strategy entries preserve quantity and fee-inclusive cost-basis reconciliation.
2. A sell spanning multiple lots is counted once at account level and once per affected strategy/sell order.
3. Legacy positions and pre-lot exits remain unattributed rather than being assigned an inferred strategy.
4. Duplicate idempotency keys cannot create duplicate lots or exit allocations.
5. Ruff and the complete pytest suite pass on the phase branch.
6. After release, inspect the paper report and Supabase ledger before interpreting any strategy sample as evidence of profitability.

Passing tests proves accounting behavior, not strategy edge or future returns. A longer forward-paper sample is still required before considering any real-money execution.
