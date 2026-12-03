# Phase 6 — Research-First Scalping System

Phase 6 is not a commitment to force frequent trades. It develops a short-horizon spot system that may abstain whenever information quality, liquidity, execution cost, or risk is unacceptable.

## Non-negotiable constraints

- Bitbank spot first; no leverage or derivatives execution.
- Paper mode remains the only permitted execution mode during this phase.
- No guarantee of profit or zero losses.
- Capital preservation and fail-closed behavior outrank trade frequency.
- Net expected edge must include fees, spread, slippage and uncertainty.
- News and AI outputs are untrusted evidence, never autonomous order instructions.
- Unknown, stale, contradictory or incomplete state means no new entry.

## Subphases

1. 6.1 Volatility, news, liquidity and contagion research — see PHASE_6_1_VOLATILITY_RESEARCH.md.
2. 6.2 News/event intelligence and provenance.
3. 6.3 Full Bitbank spot-pair scanner.
4. 6.4 Liquidity, order-book microstructure and execution-cost engine.
5. 6.5 Short-term strategy research.
6. 6.6 Portfolio risk and capital-protection gates.
7. 6.7 Cost-aware backtesting and stress testing.
8. 6.8 Walk-forward selection and paper-trading acceptance.

Each subphase is implemented and tested separately. Live order execution is out of scope.
