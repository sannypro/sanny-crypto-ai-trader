# Phase 6.8.7 — Gemini-first analysis and independent Python confirmation

## Objective

Gemini is the primary market analyst, not a post-hoc explainer. The autonomous paper-entry flow must run Gemini first on the raw market snapshot and then require the Python trading engine to independently confirm the setup.

## Stage 1 — Gemini primary analysis

For each scanner-eligible Bitbank JPY spot pair, the bot builds a bounded snapshot from:

- the current public ticker;
- the current public order book (top eight levels on each side);
- the latest 60 closed candles for each of 1m, 5m and 15m;
- recent relevant crypto news plus macro, regulatory, exchange-outage and security-incident items.

Gemini returns a strict structured schema: market bias, trend state, momentum state, volatility risk, liquidity risk, news risk, thesis, observations, risk flags, data gaps and an explicit abstain flag. Its prompt prohibits invented facts, price forecasts, win probabilities, buy/sell instructions, entry/exit timing, target/stop levels, position sizing and orders.

A pair advances only if Gemini reports bullish bias, uptrend, positive momentum, low/moderate volatility risk, low/moderate liquidity risk, low/moderate news risk, abstain=false and no data gaps. Python also independently requires that a live order-book snapshot was actually supplied; a model response cannot waive missing required market data. This is a conservative context gate, not a trading signal.

## Stage 2 — Python independent validation

Only after a qualifying Gemini analysis, StrategyResearchService.research() independently recalculates indicators across closed 1m/5m/15m candles and checks the deterministic long-only rules. The Python news guard must be clear and at least one deterministic strategy must be research_candidate with no rejection reasons.

## Stage 3 — Historical robustness and execution gates

The walk-forward selector must still return a matching passed pair/strategy, and the strategy must also be approved by the live Python research stage. Then the existing paper execution service repeats ticker freshness, candle freshness, news, order-book microstructure, portfolio risk, simulated fill pricing and idempotency checks. Only the paper ledger can record a fill. No exchange order endpoint is called.

## Fail-closed rules

- Missing GEMINI_API_KEY, provider error, invalid structured output or unavailable required candle history: NO TRADE.
- Gemini neutral/bearish/unclear, abstain=true, data gaps, or high/unknown risk: NO TRADE for that pair.
- Python strategy rejection or non-clear news guard: NO TRADE for that pair.
- Walk-forward failure or disagreement with the Python-approved strategy: NO TRADE.
- Gemini can never override deterministic Python, walk-forward or portfolio-risk controls.

## Monitoring

GET /api/v1/paper/scheduler returns the latest auto-entry result, including analysis_order=gemini_then_python, structured Gemini assessment summaries and Python validation summaries. GET /api/v1/paper/performance remains the read-only ledger/performance endpoint.

## Tests

Unit tests cover the Gemini structured response contract, Gemini-before-Python ordering, bearish Gemini rejection, model-reported data gaps, missing order-book data even when the model overlooks it, Python rejection, walk-forward rejection, missing Gemini configuration and portfolio-risk blocks. CI tests use a fake Gemini client; they verify wiring and decision gates, not live provider availability or profitability.
