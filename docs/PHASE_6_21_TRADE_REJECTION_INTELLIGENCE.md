# Phase 6.21 — Trade rejection intelligence and shadow outcomes

## Purpose

Explain where a paper-entry candidate stopped and collect forward-only outcome evidence for priceable candidates that did not receive a paper BUY. This is an observational research feature. It does not change selection or execution decisions.

## Decision-stage attribution

A shadow candidate may be recorded when a fresh ticker is available and a candidate is blocked at one of these stages:

- Provider / Gemini market-context review
- Independent Python strategy validation
- Walk-forward selection (including a Python-approved alternative not selected)
- Downstream paper execution, including microstructure or portfolio-risk checks

Market-data-pending and missing-ticker cases are deliberately excluded. A coin without sufficient closed candle history was not an actionable candidate and must not be misrepresented as a missed trade.

## Shadow markout method

The tracker records the decision-time best ask (ticker.sell), falling back to the last traded ticker price only when no usable ask is available. It stores a hypothetical reference notional of JPY 10,000; this is not reserved from the paper account.

It resolves 1-hour, 4-hour and 24-hour horizons using the first persisted closed 1-minute candle whose open timestamp is at or after the decision and whose close timestamp is at or after the requested horizon. Only bars closed by the current processing time are eligible. Missing future candles remain pending; no price is inferred from the current ticker or from pre-decision history.

The displayed net markout subtracts the configured cost assumptions:
- Two sides of the configured taker fee
- Two sides of the configured slippage buffer
- The configured spread-cost buffer

This is a forward markout, not a guaranteed executable fill and not a complete stop/target strategy simulation. It does not model queue priority, latency, market impact beyond the cost buffer, intrahorizon stop/target paths, partial fills or exchange downtime. A profitable markout does not prove that a real order could have been filled profitably.

## Dashboard and privacy

The authenticated /api/v1/paper/shadow-trades endpoint exposes bounded shadow rows to the private dashboard. The new paper_shadow_trade_outcomes table is part of the existing private paper_* metadata. PostgreSQL startup enables RLS and revokes Data API privileges from anon, authenticated and PUBLIC, retaining the server-side database connection.

Decision audits retain bounded numeric risk diagnostics: risk budget, daily loss headroom, maximum position notional, approved notional, estimated stop loss including costs, total costs, risk percentage, reward/risk ratio and rejection reason codes. Raw provider responses, prompts, request bodies and credentials are not stored.

## Operational isolation

Shadow bookkeeping is launched as a non-blocking background task from the existing paper scheduler tick, with a 60-second internal check interval and at most one active tracker task per process. Position management and the hourly auto-entry cycle never await a shadow query; tracker exceptions are caught and logged. Scheduler shutdown cancels and joins any active tracker task before the database repository closes. No scheduler cadence, strategy threshold, market-data readiness rule, risk limit, portfolio state, paper cash or order path is changed.

Keep:
- TRADING_MODE=paper
- LIVE_TRADING_ENABLED=false
- Auto-entry cadence: 3,600 seconds
- Position-management cadence: 15 seconds

## Evaluation rule

Collect a meaningful 7–14 days of resolved shadow outcomes before reviewing whether a specific gate appears systematically overstrict. Review sample size, horizon completeness, pair concentration, cost sensitivity and outcome distributions by blocked stage. Never remove a safety gate solely because a small sample of missed markouts was positive. Any future risk-rule change requires a separate research decision, walk-forward validation and paper-forward verification.
