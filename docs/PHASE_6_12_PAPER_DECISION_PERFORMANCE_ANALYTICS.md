# Phase 6.12 — Paper Trading Decision & Performance Analytics

## Status

Phase 6.12.1 baseline verification, Phase 6.12.2 ledger-derived performance regression coverage, and Phase 6.12.3 private decision-to-fill attribution are complete. Phase 6.12 remains in progress: the next work adds bounded server-side decision analytics without exposing private audit data through the unauthenticated public API.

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

### 6.12.2 — Ledger-derived performance consistency (verified 2026-12-04)
- Reviewed existing /paper/performance calculations against ledger entries and realized exits.
- Added regression tests for fee-inclusive P&L, partial exits, realized losses, open-position marks, zero trades, and unavailable/stale marks.
- Confirmed report labels distinguish SELL-fill statistics from completed round trips.
- GitHub Actions CI run #238 passed Ruff and all 222 tests. See [Phase 6.12.2 verification](PHASE_6_12_2_LEDGER_RECONCILIATION_TESTS.md).

### 6.12.3 — Private decision-to-fill attribution (verified 2026-12-04)
- The private audit execution summary now records the ledger `paper_order_id` and its related `paper_fill_id` where an order exists.
- No schema migration, new public endpoint, raw provider response, prompt, API key or market snapshot was introduced.
- A regression test confirms that both identifiers match the actual order/fill records.
- GitHub Actions CI run #241 passed Ruff and all 223 tests. See [Phase 6.12.3 verification](PHASE_6_12_3_DECISION_TO_FILL_ATTRIBUTION.md).
- Audit persistence remains best-effort; failure does not reverse a completed paper fill.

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
