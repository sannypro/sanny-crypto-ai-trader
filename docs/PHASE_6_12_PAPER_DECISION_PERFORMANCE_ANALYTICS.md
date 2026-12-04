# Phase 6.12 — Paper Trading Decision & Performance Analytics

## Status

Planning baseline committed before implementation. Phase 6.11 added bounded private auto-entry decision audits. The next phase turns the existing private evidence and paper ledger into a repeatable evaluation process without exposing private audit data through the unauthenticated public API.

## Goals

1. Measure paper-trading outcomes from the persisted ledger, not from Gemini commentary or estimated strategy claims.
2. Attribute each simulated entry and exit to its decision audit where the data is available.
3. Separate realized P&L, unrealized mark-to-market P&L, fees, turnover, and open exposure.
4. Report decision quality: eligible pairs, evaluated pairs, no-trade frequency, rejection reasons, selected strategies, and the number of decisions that led to simulated fills.
5. Keep all audit evidence private. Do not add an unauthenticated endpoint that returns private Gemini/Python decision evidence.
6. Preserve paper-only operation, existing hourly cadence, risk gates, and the virtual starting balance.

## Implementation sequence

### 6.12.1 — Baseline and contract review
- Verify Phase 6.11 schema, sanitization, PostgreSQL grants, and CI.
- Capture a baseline of account cash, positions, orders, fills, decision audits, and scheduler state.
- Confirm that missing audit rows before the next due cycle are expected.

### 6.12.2 — Ledger-derived performance consistency
- Review existing /paper/performance calculations against ledger entries and realized exits.
- Add regression tests for fee-inclusive P&L, partial exits, open-position marks, zero trades, and unavailable/stale marks.
- Ensure report labels distinguish SELL-fill statistics from completed round trips.

### 6.12.3 — Private decision-to-fill attribution
- Persist only stable internal references needed to associate an entry decision with its paper order.
- Do not persist provider raw responses, prompts, API keys, or full market snapshots.
- Ensure audit write failures never reverse a completed paper fill.

### 6.12.4 — Decision analytics aggregation
- Add bounded, server-side aggregation for daily and all-time decision outcomes.
- Include no-trade rate, rejection-reason counts, strategy selection counts, fill conversion, and realized outcomes.
- Keep the raw audit table inaccessible to Supabase anon/authenticated roles and do not publish raw evidence via public routes.

### 6.12.5 — Verification and forward observation
- Run Ruff and the full test suite.
- Verify PostgreSQL RLS and grants after application startup.
- Observe at least one naturally due hourly auto-entry cycle; never shorten cadence or force an order for a demo.
- Compare analytics against raw ledger totals and document any data gaps.

## Safety invariants

- TRADING_MODE=paper
- LIVE_TRADING_ENABLED=false
- No exchange private API, signing, live order placement, or cancellation.
- No forced trades and no fabricated profits.
- Existing risk sizing, daily-loss lock, position limits, microstructure checks, and one-hour auto-entry interval remain unchanged.
- A strategy is not promoted based on a small sample or a single profitable trade.

## Exit criteria

Phase 6.12 is complete only when analytics reconcile to the paper ledger, decision attribution is bounded and private, all automated tests pass, PostgreSQL access controls are verified, and the report explicitly distinguishes realized from unrealized performance. Profitability is not an exit criterion; it must be demonstrated by a sufficiently long, out-of-sample paper-forward record.
