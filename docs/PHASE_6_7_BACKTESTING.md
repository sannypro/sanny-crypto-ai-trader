# Phase 6.7 — Cost-Aware Backtesting and Stress Tests

## Method

The backtest consumes stored, confirmed-closed 1m/5m/15m candles and applies the same long-only trend-pullback and confirmed-breakout hypotheses researched in Phase 6.5. Signals are evaluated only after a candle closes; entry occurs at the following 1m candle open. It does not fill at the signal candle close.

A backtest position is long-only spot, one pair at a time, with no leverage or shorting. Stop distance and target are fixed at signal time using 1.0 ATR and 1.5 ATR. If a following-bar open has already moved beyond the stop or target, the setup is skipped. If both stop and target are touched in the same candle, the stop is assumed to happen first. A stop gap fills at the worse candle open; end-of-data open positions are liquidated at the final close.

## Costs and sizing

Per-side taker fee, slippage and spread are applied to both entry and exit. Fee metadata comes from the Bitbank public pair catalogue when available; otherwise the configured assumed fee is reported. Position size is the lesser of a 0.5% equity stop-risk budget and a 20% equity notional cap, constrained by available simulated cash and quantity step. The backtest has an initial 2% daily loss lock, 8 trades/day limit, 3-loss daily stop and 30-minute post-loss cooldown.

## Metrics and benchmarks

The report includes net return, buy-and-hold and cash benchmarks, maximum drawdown, win rate, profit factor, expectancy, average win/loss, fees, estimated execution costs, exposure time, consecutive losses and daily/cooldown blocks.

## Stress suite

The engine reruns the same signal history under:
- doubled taker fees;
- doubled slippage;
- tripled spread cost;
- combined doubled fees/slippage, tripled spread cost and an extra 150 bps stop-gap penalty for a flash-crash-style adverse exit.

These are deterministic what-if shocks, not statistical estimates of crash probability.

## API and limitations

GET /api/v1/backtest/run/{pair}?strategy=trend_pullback&initial_capital_jpy=100000&limit=1000

Historical news is not applied to past entries because a complete, timestamped news archive and historical source-availability timeline are not yet available. The report flags historical_news_filter_applied=false. No future data is used for signal generation; no execution, account integration or order placement exists.

Candle backtests still cannot reproduce queue priority, hidden liquidity, websocket gaps, partial fills, exchange outages or exact latency. Results are hypotheses for the next walk-forward selection stage, not proof of future profitability.
