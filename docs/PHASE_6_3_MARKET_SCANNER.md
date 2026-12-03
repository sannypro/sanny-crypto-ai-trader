# Phase 6.3 — Dynamic Bitbank JPY Spot Market Scanner

## Market universe

The scanner does not hard-code token symbols. It reads:
- public Bitbank GET /tickers_jpy from https://public.bitbank.cc for all JPY tickers;
- public GET /v1/spot/pairs from https://api.bitbank.cc/v1 for pair metadata and order-suspension flags;
- public GET /v1/spot/status from https://api.bitbank.cc/v1 for NORMAL/BUSY/VERY_BUSY/HALT status and live minimum amount.

The two catalog endpoints are documented by Bitbank as not requiring authentication. The scanner only selects quote_asset=JPY; non-JPY pairs remain out of scope for the initial JPY-only spot implementation.

## Eligibility gates

A JPY pair is rejected when it is disabled, order trading or the buy/sell side is suspended, exchange status is unavailable or not NORMAL, ticker is missing/stale/future-dated, price/volume fields are invalid, quote is locked/crossed, estimated 24h turnover is below the configured floor, or spread is above the configured ceiling.

The effective minimum order amount is the greater of pair metadata unit_amount and current exchange-status min_amount. Maker/taker quote-fee rates are exposed for later execution-cost modelling.

## Metrics and rank

Estimated quote turnover = latest price × reported 24h base-asset volume. This is a screening estimate; actual fills and execution costs require order-book depth and fee-aware modelling in Phase 6.4.

Spread in bps = (best ask − best bid) / midpoint × 10,000.

Eligible pairs receive a 0–100 market-quality score with weights:
- 50% turnover/liquidity score (log-scaled above the configured turnover floor);
- 35% spread score;
- 15% ticker freshness score.

This score is not a profit probability, expected return, buy/sell signal, or ranking of assets likely to rise. Higher volatility is not rewarded. Phase 6.4 will add depth/impact and further rejection gates.

Initial defaults are 5,000,000 JPY estimated 24h turnover, 30 bps maximum spread, and 90 seconds maximum ticker age. These are configurable engineering guardrails to validate against real Bitbank observations and backtest/paper fills; they are not claimed to be optimal thresholds.

## API

GET /api/v1/scanner/bitbank/jpy?limit=50

The response includes universe/ticker counts, configured thresholds, candidate scores, fees, estimated turnover, price movement, exchange state and explicit rejection reasons.

## Safety

This endpoint only reads public market data. It never reads user balances or submits/cancels orders. Missing catalogue/status information fails closed. Live trading remains disabled.
