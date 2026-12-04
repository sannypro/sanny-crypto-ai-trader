# Phase 6.14 — Adaptive Multi-Strategy Research

## Scope and release boundary

This phase adds two long-only spot research families beside the existing trend pullback and confirmed breakout hypotheses:
- `mean_reversion`: a range-bound oversold recovery hypothesis.
- `dip_buying`: a confirmed oversold-recovery hypothesis that can be researched in bearish, neutral or transitional market context.

The complete fixed library is `trend_pullback`, `confirmed_breakout`, `mean_reversion` and `dip_buying`. All four are evaluated by the same chronological expanding-window walk-forward selector and fee/slippage/spread-aware backtest. No strategy is selected from its in-sample return alone.

This phase remains Bitbank JPY long-only spot and paper-only. It does not add shorts, leverage, private exchange API calls or live orders. The Gemini provider gives descriptive context; it no longer requires bullish/uptrend/positive momentum before independent Python research begins. Extreme/unknown volatility, unknown/high liquidity or news risk, abstention, data gaps, missing order book, failed strategy qualification or any independent risk failure still blocks the paper entry path.

## Fixed strategy hypotheses

### Trend pullback
Uses existing multi-timeframe bullish regime, EMA alignment, RSI recovery, positive MACD histogram, volume and volatility conditions.

### Confirmed breakout
Uses existing closed-candle breakout confirmation, relative volume/ADX, higher-timeframe bullish regime and news/volatility constraints.

### Mean reversion
Requires a sideways higher-timeframe environment (at least one of 5m/15m is sideways and neither is outside sideways/transitional), no high volatility, 1m RSI 25–45 and rising, a recent lower Bollinger Band excursion followed by a close back above the band, a positive candle, sufficient relative volume and clear current news guard.

### Dip buying
Does not require the higher-timeframe regime to be bullish. It requires a lower Bollinger Band excursion within the latest three closed 1m candles, rising oversold RSI, a positive close reclaiming EMA(9) and the prior candle high, and volume confirmation. In non-high volatility the fixed hypothesis uses RSI 20–40 and relative volume >=1.0; in high volatility it tightens to RSI 30–32 and relative volume >=1.5. Extreme/unknown volatility does not pass the Gemini context gate. This is a confirmation-based dip hypothesis, not blind averaging down.

## Risk and cost assumptions

Backtests continue to use closed 1m/5m/15m candles, enter on the next 1m candle open and model the configured taker fee, slippage and spread buffers. Existing per-trade, daily-loss, consecutive-loss and position-size rules remain in force. Trend pullback, breakout and mean reversion use the existing 1.0 ATR stop / 1.5 ATR target scenario. Dip buying uses a wider 1.2 ATR stop and 1.8 ATR target scenario to reflect the added volatility of buying a pullback; these are fixed research assumptions, not optimized parameters or guaranteed outcomes.

The same walk-forward qualification thresholds apply to every family. A strategy must qualify in training and remain profitable after costs in the required out-of-sample folds and stress tests. Undefined profit factor fails closed. Multiple trials increase model-selection risk; the number of families tested is reported in the selector output. PBO and Deflated Sharpe Ratio are still not computed.

## Gemini and Python responsibilities

Gemini describes market bias, trend, momentum, volatility, liquidity and news risk. Bearish or mixed direction is not by itself a veto. Python independently evaluates all four fixed strategy families from closed candles; the walk-forward selector chooses among validated families; the existing paper execution service rechecks ticker freshness, news, order-book depth, fees/slippage and portfolio risk before any paper ledger write.

Gemini output cannot place an order or override Python, walk-forward, microstructure or portfolio-risk checks.

## Validation and deployment

This branch is research implementation only. Passing CI verifies deterministic code/tests, not profitability. Before production adoption, compare each family using Bitbank historical data and untouched walk-forward folds, then conduct paper-forward observation and review false-positive behavior. No change to production/main is implied by this branch.


## Phase 6.15 follow-on — complete Bitbank JPY universe review

The autonomous entry path now considers every scanner-eligible Bitbank JPY spot pair, rather than slicing the ranked list to the first three. The configured research capacity is up to 200 pairs. The scanner's returned candidate set must cover the full JPY catalogue; if the catalogue is truncated or the eligible count exceeds configured capacity, the cycle fails closed and creates no entry rather than buying from a partial comparison.

Each eligible pair receives the same sequential Gemini context review. Pairs with complete data and an acceptable context/risk assessment then receive deterministic Python strategy review; Gemini abstentions, data gaps, unsafe liquidity/news context or missing order-book data remain blocked before Python. Every Python-approved pair is then passed to the cross-pair walk-forward selector. Only the single selected pair/strategy can reach the existing fresh-data, news, order-book, fee/slippage and portfolio-risk rechecks. If nothing qualifies, the correct result remains no trade.

Open-position monitoring is a separate, faster process already present in this codebase: while the Render worker is running, the leased scheduler calls the paper position manager every 15 seconds. It marks each open position from the current Bitbank ticker, updates the high-watermark/trailing stop, and simulates a reduce-only paper SELL when the persisted stop, trailing stop or take-profit condition is reached. It does not run a new Gemini request for every 15-second mark; new-market research remains on its separate entry-decision cadence. Missing/stale ticker or unusable order-book data blocks a simulated exit and is recorded as such rather than fabricating a fill.

This improves universe coverage and keeps held assets under frequent rule-based monitoring while the Render service is awake. The GitHub Actions one-shot runner adds best-effort position-management passes about every five minutes; neither schedule is a guarantee of real-time monitoring or exits before a loss. Fast gaps, API delays, exchange restrictions, stale data, spread and slippage can still cause a simulated exit below entry or block the exit. Everything remains paper-only and the branch is not a production deployment.


## Production deployment note

The current production main commit as of 2026-12-05 08:45 JST is `3e1f409fd45f12a76c8ee71b181460e705a9260b`. CI passed Ruff and 270 tests. The code remains paper-only. A fresh full-universe cycle using the new runner capacity is pending the next persisted hourly entry slot.
