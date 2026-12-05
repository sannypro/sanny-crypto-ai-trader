# Phase 6.23 — FIFO strategy performance attribution

## Purpose

Expose the strategy-level accounting already supported by the paper ledger and extend it to open inventory. The dashboard can now answer:

- How much realized paper P&L came from each originating BUY strategy?
- How many SELL allocations were positive, negative or breakeven for that strategy?
- What inventory remains open under each strategy, with its FIFO cost basis and fresh market mark?
- How much historical realized P&L or open inventory cannot be attributed safely?

## Accounting rules

Realized P&L follows the originating BUY order's `metadata_json.strategy` through the persisted FIFO lot allocation. SELL fees are allocated proportionally by the ledger, and the entry lot cost basis already includes its BUY fee. A SELL that spans multiple strategy lots is split by its actual FIFO allocations; it is not assigned wholesale to the latest or currently selected strategy.

Open inventory is grouped by the strategy stored on each lot's originating BUY order. Quantities and cost basis are reported per pair, never summed across different coins. Marked value and unrealized P&L use the same fresh ticker snapshot already required by the account performance report.

Missing, legacy or malformed strategy metadata is not inferred. Such realized exits and open lots are shown separately as unattributed. Unattributed realized P&L is still included in account-level P&L; it is only excluded from strategy rows.

## Interpretation

- Strategy win rate is calculated only from realized SELL allocations attributed to that strategy.
- A SELL can allocate to more than one strategy when its FIFO quantity crosses multiple entry lots. This is intentional.
- Profit factor remains undefined when the strategy has no realized gross losses.
- Open-position unrealized P&L is a live paper mark, not a completed outcome.
- Small sample sizes are descriptive only; the dashboard does not rank, promote or disable strategies based on these values.
- Shadow candidate markouts remain a separate hypothetical dataset and are never combined with actual paper fills.

## Safety invariants

- Paper execution remains the only execution mode; live trading remains disabled.
- No order is created by analytics, no cash or position balance is changed, and no risk threshold is modified.
- No strategy is automatically selected or tuned based on low-sample outcomes.
- No database schema change or migration is required; existing private FIFO lot and order metadata are read only.
- Dashboard endpoints remain behind the existing dashboard session authentication.
