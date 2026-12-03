# Phase 5 — Advanced Market Intelligence

## Scope

This phase adds deterministic, read-only market context on top of the stored OHLCV candle history. It does not create strategy entries, send orders, or enable live trading.

## Deterministic metrics

- ADX(14), +DI and -DI use Wilder smoothing.
- Trend regime uses ADX strength, EMA(21/50) alignment and directional DI confirmation.
- Volatility regime compares the latest ATR percentage with a trailing median computed from prior candles only.
- Momentum score combines RSI, price distance from EMA(21) normalized by ATR, and MACD histogram normalized by ATR. The result is bounded to -100..100.
- Volume anomaly compares the latest candle volume with the average volume of the preceding 20 candles; the current candle is excluded from its own baseline.
- Breakout candidates compare the latest close with the prior 20-candle high/low. Confirmation requires an explicitly closed candle, relative volume >= 1.5, and ADX >= 20.
- Condition score is a heuristic market-readability score based on regime, momentum alignment, volatility, volume and breakout context. It is not a win probability or expected return.

## Interpretation limits

All fields are descriptive. A breakout candidate can remain unconfirmed when the latest candle is still open, the volume baseline is unavailable, or ADX confirmation is missing. The engine uses no future candles when forming current volume/volatility baselines.

## Data requirements

The calculations require stored candle history. The market-data pipeline must first ingest REST candle history or create candles from the optional public stream. Results may show unknown or null fields during indicator warm-up.

## Safety

Live execution remains disabled by default. Phase 5 cannot place, cancel, or modify exchange orders.
