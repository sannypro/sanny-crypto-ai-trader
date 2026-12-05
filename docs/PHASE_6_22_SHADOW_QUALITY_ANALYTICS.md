# Phase 6.22 — Shadow data validation and decision-quality analytics

## Purpose

Turn the Phase 6.21 shadow ledger into transparent, production-quality analytics. The feature answers:
- Which decision stage blocks priceable candidates most often?
- How many shadow scenarios have resolved at 1h, 4h and 24h?
- What share of resolved hypothetical outcomes were positive after configured costs?
- How much of the recent rejection-reason sample is complete?

## Aggregation rules

All-time and trailing-seven-day candidate counts, pending counts, stage distributions and horizon statistics are calculated by database aggregates over the full matching shadow ledger. The dashboard's recent trade table remains separately bounded (100 rows by default).

Rejection reasons and pairs are ranked from a bounded newest-row sample. The API explicitly reports sampled and total candidate counts, plus a completeness flag. A bounded sample is never represented as a complete ranking.

Win rate is calculated only among horizon outcomes marked resolved, and only from the net hypothetical markout after the stored fee, slippage and spread assumptions. Missing future candles remain pending and are excluded from win-rate denominators. These are hypothetical long markouts, not historical executable fills or a paper/live portfolio win rate.

## Walk-forward candidate coverage

When Python approves multiple strategies for a pair but walk-forward chooses only one, each unselected strategy on that same pair is retained as its own shadow candidate. Strategies on other approved pairs remain separately attributed. This avoids hiding selection-stage rejections merely because a different strategy for the same coin won.

## Scheduler observability

The dashboard displays the elapsed time of an in-progress auto-entry cycle. A currently running retry is distinguished from an error left by a previously recovered abandoned run. A long cycle is visible without cancelling it or bypassing the Gemini/Python/selection/risk gates.

Gemini HTTP requests have their own bounded timeout and configured fallback. The UI reports elapsed time only; it does not treat a cycle as failed just because it takes longer than a single request.

## Safety invariants

- Paper-only execution remains enabled; live trading remains disabled.
- No risk threshold, signal threshold, pair-readiness requirement or scheduler cadence is relaxed.
- Shadow analytics never change an entry decision.
- The dashboard never combines hypothetical markouts with actual paper-account realized P&L.
- The paper cash balance, orders, fills and positions are not touched by shadow analytics.
