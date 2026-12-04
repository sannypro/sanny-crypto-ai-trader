# Phase 6.5 — Multi-Timeframe Short-Term Spot Strategy Research

## Scope

Research only. Four long-only spot hypotheses are evaluated from closed 1-minute, 5-minute and 15-minute candles: trend pullback, confirmed breakout, range mean reversion and confirmed dip buying. There is no short selling, leverage, broker integration, order creation or live execution.

## Time alignment and data quality

The service retrieves stored normalized candle events, chooses the newest received revision for each interval/timestamp, and uses only confirmed closed candles. Trade-aggregated candles must explicitly have is_closed=true. Historical REST candles without a close marker are accepted only when the full candle interval has ended according to the exchange timestamp. Each timeframe must have sufficient history and a fresh latest candle, and the latest timeframe close times must be aligned. Missing or stale data produces insufficient-data/rejected candidates, not inferred candles.

## Strategy hypotheses

### Trend pullback

- 5m and 15m market regime must both be bullish.
- Latest 1m EMA(9) must be above EMA(21), and close above EMA(21).
- 1m RSI must be between 45 and 70.
- MACD histogram must be positive.
- 1m volume ratio must be available and at least 0.8.
- 1m and 5m volatility must not be classified as high.
- Current news guard must be clear.

### Confirmed breakout

- 1m breakout must be confirmed by a closed candle, relative volume and ADX using the Phase 5 engine.
- 5m and 15m regimes must both be bullish.
- High volatility and non-clear news guard reject the setup.

### Range mean reversion

- 5m and 15m regimes must be sideways/transitional, with at least one sideways regime; strong bearish regimes are not treated as a range.
- 1m RSI must be 25–45 and rising; price must reject a recent lower Bollinger Band touch with a positive candle.
- 1m relative volume must be at least 0.8 and volatility must not be high.
- Non-clear news guard rejects the setup.

### Confirmed dip buying

- Can be researched in bullish, bearish or transitional regimes; a bearish label alone does not veto research.
- A lower-Bollinger excursion must occur within the latest three closed 1m candles, then RSI must recover and price must reclaim EMA(9) and the prior candle high with a positive close.
- Relative volume must be at least 1.0 in non-high volatility, or 1.5 with RSI 20–32 in high volatility.
- Non-clear news guard rejects the setup. High volatility therefore raises confirmation requirements rather than making a dip automatically buyable.

These filters are testable hypotheses, not proven profitable strategies. Parameters are fixed research defaults initially and must be selected/validated using walk-forward tests, not optimized on the final holdout set.

## Fee-aware price scenarios

For each candidate, a hypothetical entry reference is the latest closed 1m close. Stop distance is 1.0 ATR; target distance is 1.5 ATR. This gives a gross target/stop ratio of 1.5 before trading costs.

Round-trip cost hurdle = 2 × taker fee per side + 2 × per-side slippage buffer + spread buffer. If a Bitbank pair's taker fee metadata is available it is used; otherwise a configured assumption of 12 bps per side applies and the response identifies that assumption. Slippage buffer defaults to 5 bps per side and spread buffer to 10 bps. These are provisional conservative assumptions, not universal Bitbank fee quotes. The target-headroom test requires 10 bps after the estimated cost buffers.

ATR target movement minus estimated costs is a scenario headroom, not expected return, certainty of a fill, or win probability. Actual fills require Phase 6.4 depth checks and later realistic backtesting.

## News guard

The strategy research service checks the stored news collection. No stored stories or an ingestion run older than one hour means the news guard is unavailable/stale; recent high-impact uncorroborated items block candidates. A clear state means a recent news collection exists and no high-impact rule match was found; it does not prove there is no relevant news.

## API

GET /api/v1/strategy/research/{pair}?limit=200

The endpoint is read-only. All candidates have long_spot_only side and trade_execution_enabled=false. The response explicitly lists missing execution checks such as fresh order-book costs, portfolio risk limits and paper forward validation.

## Safety and interpretation

A candidate is not an order or a recommendation. Indicators and rule matches can fail. No zero-loss or profitability guarantee is possible. A strategy that does not clear the transaction-cost hurdle or has incomplete market/news data must be rejected or left without research approval.
