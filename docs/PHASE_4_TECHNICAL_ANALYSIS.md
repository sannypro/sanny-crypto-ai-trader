# Phase 4 — Technical Analysis and Indicator Engine

## Calculation engine

The Phase 4 indicator engine is deterministic, implemented with Python Decimal arithmetic, and independent of the exchange adapter. It calculates:

- SMA 20
- EMA 9, EMA 21, EMA 50
- RSI 14 using Wilder smoothing
- MACD 12/26/9
- Bollinger Bands 20 with 2 population standard deviations
- ATR 14 using Wilder smoothing
- Rolling VWAP 20 using typical price and volume
- Pivot-based support and resistance candidates with configurable clustering tolerance

## Warm-up and data rules

An indicator remains null until its required lookback is available. The engine does not fill missing warm-up values with zero or guessed values. Input candles must share one pair and interval, be strictly time-ordered with unique timestamps, use positive OHLC values, and have internally consistent high/low values.

The Bollinger standard deviation uses population variance over the requested period. Rolling VWAP uses typical price (high + low + close) / 3. A zero-volume window returns null.

## Support and resistance

Levels are derived from confirmed local pivot highs/lows with configurable left/right bars. Nearby pivot prices are clustered by a basis-point tolerance. The output includes touch count and distance from the latest close. These are descriptive chart levels, not guarantees that prices will hold.

## API

- GET /api/v1/analysis/indicators/{pair}?interval=1min&limit=200

The service reads stored candle events, filters by interval, selects the latest stored revision for each candle timestamp, and computes a descriptive indicator series. It does not generate buy/sell orders or trading recommendations.

## Interpretation

The response includes descriptive context only:
- close above or below EMA 21;
- RSI below 30, between 30 and 70, or above 70;
- close below, inside, or above Bollinger Bands.

These states are not trading signals by themselves. Strategy logic, transaction costs, portfolio risk checks, backtests, and paper execution are future phases.

## Test coverage

Unit tests cover indicator warm-up, rising/falling/flat RSI, MACD signal warm-up, Bollinger symmetry, ATR, rolling VWAP, malformed candle data, and pivot support/resistance. Service tests cover interval filtering and candle revisions. API tests cover missing history and invalid lookback values.
