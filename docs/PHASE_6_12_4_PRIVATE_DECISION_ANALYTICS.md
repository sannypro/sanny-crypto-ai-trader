# Phase 6.12.4 — Private decision analytics aggregation

Date: 2026-12-04 (UTC)
Status: Verified

## Purpose

Turn the private paper-entry decision audit history into bounded daily and all-time aggregates. The aggregation runs server-side in the existing paper ledger repository and does not expose raw Gemini/Python audit rows through HTTP or the Supabase Data API.

## Aggregate output

The private repository method `get_auto_entry_decision_analytics` returns:

- All-time and current Asia/Tokyo calendar-day decision totals.
- Exact state counts, including NO TRADE and filled decisions.
- NO TRADE rate and decision-to-order-link conversion rate.
- Exact strategy-selection counts.
- Exact summed scanner-eligible and evaluated-pair counters.
- Exact counts of audit records containing a linked paper order ID and paper fill ID.
- Top rejection-reason counts from a bounded recent sample (maximum 500 decision rows per period).

The state, strategy, pair, order-link and fill-link counts are SQL aggregates over the full history for the requested account/period. Rejection-reason details use a separate sample of at most 500 most-recent audit rows per period. The output includes the sample limit, sampled-row count and `rejection_reason_counts_complete`; when the period contains more rows than the sample, the detail is explicitly marked incomplete rather than being presented as all-time exhaustive.

Future-dated audit rows are excluded from both daily and all-time aggregates.

## Realized outcome limitation

The aggregate includes realized P&L, realized exit count, winning/losing exits and profit factor from the paper ledger. These are deliberately labelled `account_level_only`.

The current `paper_realized_exits` table records pair, quantity, realized P&L and timestamp, but not the originating entry decision/order ID. Therefore individual SELL exits cannot currently be attributed reliably to a particular AI decision or strategy, especially if a pair has more than one entry over time. No timestamp/pair guess is used to claim per-decision profit. Decision-to-order/fill attribution for BUY entries remains available from Phase 6.12.3.

## Privacy and compatibility

- No new public HTTP endpoint was added.
- Raw audit history remains private.
- The existing RLS and anon/authenticated/PUBLIC SELECT revocations are unchanged.
- No schema migration or change to the paper order/fill ledger was required.
- No raw provider response, prompt, API key, credential or full market snapshot is returned in the aggregate.

## Tests and verification

Regression tests cover:
- Daily JST versus all-time period boundaries.
- State counts and NO TRADE rate.
- Strategy selection counts.
- Order/fill link conversion counts.
- Rejection-reason count aggregation.
- Bounded rejection sampling and incomplete-sample flags.
- Account-level realized loss reporting with explicit non-attribution.
- Invalid sample limits and timezone handling.

GitHub Actions CI run #247 completed successfully:
- Ruff: all checks passed.
- Pytest: 226 passed.

## Live Supabase safety snapshot

Read-only verification after implementation:
- Initial and current virtual cash: JPY 100,000.
- Paper orders: 0.
- Paper fills: 0.
- Open positions: 0.
- Decision audit rows: 0.
- Audit table RLS: enabled.
- SELECT for anon, authenticated and PUBLIC: denied.

The live paper account has no decision history yet, so its current analytics are legitimately zero/empty. No profit is claimed.

## Safety invariants

TRADING_MODE remains paper and LIVE_TRADING_ENABLED remains false. The scheduler invocation cadence, one-hour autonomous-entry interval, risk gates, virtual balance and simulated execution path are unchanged. No trade is forced to create analytics examples.
