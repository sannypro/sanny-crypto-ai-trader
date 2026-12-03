# Phase 6.6 — Portfolio Risk and Capital Protection

## Scope and data contract

This phase adds a read-only paper-portfolio risk evaluator. It requires a user-supplied portfolio snapshot (equity, available cash, today's realized/unrealized PnL, open positions with average entry/current mark/stop, trade count, consecutive losses and last-loss time). It does not read a Bitbank account, persist portfolio accounting, or send an order. A missing stop on an existing position fails closed because its downside cannot be estimated from this contract.

## Initial risk limits

- Daily loss stop: 2.0% of equity (existing global default).
- Risk budget per new trade: 0.5% of equity.
- Maximum aggregate open stop risk: 1.5% of equity.
- Maximum single-position notional: 20% of equity.
- Maximum total spot exposure: 60% of equity.
- Keep at least 20% of available cash unallocated.
- Maximum 3 concurrent positions.
- Maximum 8 entries per day.
- Stop new entries after 3 consecutive losses.
- 30-minute cooldown after the latest loss.
- Reject a new entry for a pair already held; no averaging down or pyramiding.

These are conservative initial engineering defaults for paper testing, not optimal parameters and not guarantees against losses.

## Position-size calculation

Reference risk per unit = entry reference price − stop reference price (long spot only).

Risk-based quantity = (equity × per-trade risk percentage) ÷ reference risk per unit.

The output is further capped by single-position notional, remaining aggregate exposure, available cash after reserve, existing open risk headroom, and exchange amount step/minimum. Quantity is rounded down to the exchange amount step. If the result is below minimum amount or any limit cannot be evaluated, the result is rejected.

## Daily loss and kill switches

Daily loss percentage is derived from the negative of realized plus unrealized day PnL divided by equity; positive PnL does not offset prior risk constraints beyond the net value. At or above the daily loss limit the engine rejects entries. The same applies to trade-count, consecutive-loss and post-loss cooldown rules.

Existing positions without a valid long stop or current mark invalidate the portfolio risk snapshot. Unknown portfolio exposure is not treated as zero.

## API

POST /api/v1/risk/evaluate

The endpoint accepts a candidate reference entry/stop and a paper portfolio snapshot. It returns a proposed quantity, notional, estimated stop risk, risk budget, exposure, remaining cash and explicit rejection reasons. The endpoint never submits orders and rejects if the service is not in paper mode with live trading disabled.

## Limitations

A stop reference is not a guaranteed fill. Gaps, flash crashes, latency, order-book depletion, fees, slippage, exchange outages and partial fills may produce losses beyond the modelled stop risk. This is a risk limit calculator, not financial advice and not a profitability guarantee. The snapshot must later be replaced by an audited paper ledger before forward testing.
