# Phase 6.8 — Conservative Walk-Forward Strategy Selection

## Purpose

Do not pick a strategy because one historical backtest looks best. The selector only names a candidate after repeated chronological out-of-sample (OOS) tests. A failed or incomplete validation returns NO TRADE.

## Data and split policy

- Uses closed 1m, 5m and 15m candles for the same Bitbank JPY spot pair.
- Minimum history: 1,800 1-minute training candles plus five non-overlapping 240-candle OOS windows (at least 3,000 closed 1m candles total).
- The training window expands after every OOS fold. Each fold's training strategy choice is made without using that fold's future test candles.
- Higher-timeframe candles are included only if their close timestamp is at or before the respective train/test boundary.
- Only two previously specified strategy families are tested. There is no parameter-grid search in this stage.
- PBO and Deflated Sharpe Ratio are not reported as measured; the current strategy trial set and return-history design do not support a calibrated estimate.

## Training qualification

Each training-selected strategy must have:
- at least 12 closed trades;
- positive net return after modeled taker fees, slippage and spread;
- maximum drawdown no greater than 6%;
- effective profit factor at least 1.05. If there are positive winners and no losing trades, the selector treats profit factor as unbounded for this internal hurdle; the report retains the engine's original null value.

A ranking score subtracts 0.75 times training max drawdown from net return. The score is used only to pick between the two fixed candidates in the training window, never to rank future performance.

## OOS and stress qualification

Each of the five OOS windows is evaluated with the strategy selected from its preceding training window. Each OOS fold must have:
- at least 5 trades;
- positive net return after costs;
- max drawdown no greater than 3%;
- effective profit factor at least 1.05;
- a flash-crash stop-gap stress result with max drawdown no greater than 6% and return no worse than -2.5%.

The pair/strategy can pass only when at least four of five folds pass, at least four folds have positive net return, at least 25 OOS trades exist in total, the same strategy is selected in 100% of training folds, compounded OOS return is positive, and aggregate OOS/stress drawdown limits pass.

## Market-wide endpoint

GET /api/v1/selection/market-wide?max_pairs=3&candle_limit=6000

The scanner ranks live Bitbank JPY spot pairs by observable market-data quality. The selector then researches up to the three highest-ranked eligible pairs with enough stored history. It uses pair-specific taker fee metadata when available. A missing history, invalid frame, unavailable stress result or failed criterion prevents selection.

## Safety and interpretation

- No account access, order placement, or live trading.
- Historical news filtering is not applied because there is not yet a reliable time-versioned news archive for each historical decision point.
- The emergency kill switch and portfolio risk controls remain separate.
- The thresholds are conservative engineering gates, not statistically optimized guarantees. A selector pass is permission to continue paper-forward validation only, never proof of profitability or zero future losses.
- If no pair clears every gate, the only valid result is NO STRATEGY PASSED / NO TRADE.


## Cross-pair selection and compute controls

OOS results are used as qualification gates, not as a leaderboard. If multiple pairs pass, the selector uses their pre-validation Bitbank scanner rank (which measures live spread/liquidity/freshness) as the deterministic tie-breaker rather than selecting the highest OOS return. All five folds must select the identical strategy family (100% consistency); a strategy switch across folds means no selection. Rolling market-intelligence context is bounded to the latest 250 closed candles per timeframe; this covers the longest current EMA warm-up plus ADX/volatility/volume lookbacks while avoiding repeated full-history recalculation.
