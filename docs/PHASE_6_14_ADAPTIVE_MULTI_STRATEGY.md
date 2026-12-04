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
