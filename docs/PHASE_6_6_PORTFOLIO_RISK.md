# Phase 6.6 — Portfolio Risk and Capital Protection

## Scope and execution boundary

This stage adds deterministic pre-trade risk evaluation for long-only spot research and paper trading. It has no private Bitbank API, balance fetch, order placement, cancellation or exchange execution code. The emergency kill switch is configured through the operator environment variable RISK_KILL_SWITCH_ENABLED=true; there is deliberately no unauthenticated public endpoint that can switch it off again.

## Entry gates

A proposed entry is blocked unless:
- strategy candidate is explicitly approved by the upstream research process;
- market data is fresh, the news guard is clear, and the current order-book state is ready;
- Bitbank pair metadata says it is enabled and buy/sell trading is not suspended;
- Bitbank pair status is NORMAL;
- the pair is not already present in open positions;
- a long-only stop is strictly below entry, and an optional target is above entry;
- daily loss, daily trade count, open-position count, consecutive-loss and post-loss cooldown controls all pass;
- resulting quantity meets Bitbank's minimum order amount and configured minimum quote notional.

Any missing pair metadata/status fails closed. This stage accepts a paper-portfolio snapshot as input; it does not yet read balances from an account or claim those values are authoritative.

## Position sizing

Risk budget = min(equity × risk-per-trade %, remaining daily-loss budget).

Per-unit stop exposure includes entry-to-stop price distance plus estimated round-trip fee/slippage/spread cost. Quantity is the lesser of risk-budget size and available notional capacity from per-position cap, available cash and remaining total portfolio-exposure cap, rounded down to the pair's unit_amount step.

Estimated stop loss including cost must not exceed the risk budget. Estimated total costs are explicitly reported. The engine does not assume a stop order will fill at the trigger; gaps, volatility, partial fills and outages can produce larger losses.

## Initial configurable guardrails

- 0.5% maximum planned equity risk per entry;
- 2% maximum daily loss (existing MAX_DAILY_LOSS_PCT setting);
- 20% of equity maximum notional per new position;
- 50% of equity maximum aggregate portfolio exposure;
- maximum 3 open positions and 8 entries per day;
- maximum 3 consecutive losses and a 30-minute post-loss cooldown;
- JPY 1,000 minimum notional and 1.4 minimum gross reward/risk ratio;
- explicit emergency kill switch, disabled by default.

These are conservative initial software settings, not statistically optimized thresholds or guarantees.

## API

- GET /api/v1/risk/controls — read-only active thresholds and execution mode.
- POST /api/v1/risk/evaluate — receive a paper portfolio snapshot and a proposed long-only entry; verify current Bitbank pair state and return approved size or explicit block reasons.

The request's P&L/exposure values must come from the trusted paper ledger in a future integration. Do not expose this unauthenticated research endpoint as a broker order path. The response only calculates a notional/quantity; it does not reserve cash or create orders.

## Required future work

The next stage will build realistic cost-aware backtests and stress scenarios. The paper ledger must become the authoritative source for equity, daily P&L, positions, trade count, cooldown and kill-switch state before any automated portfolio action is considered.
