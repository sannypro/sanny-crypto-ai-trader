# Phase 6.8 — Walk-Forward Strategy and Market-Wide Selection

## Objective

Select a short-term long-only spot research hypothesis only when it passes multiple untouched future windows. Pair candidates originate from the dynamic Bitbank JPY scanner; there is no hard-coded token shortlist.

## Walk-forward structure

- Requires at least 930 closed 1-minute training candles and two forward test windows of at least 60 one-minute candles each.
- The initial training window is 65% of available one-minute history (at least 930 bars).
- The remaining history is divided into two sequential out-of-sample test windows.
- Fold 2 uses an expanding training window that includes fold 1's now-observed history.
- In each fold, both Phase 6.5 strategies are evaluated on training data only. The training winner must have positive net return, at least two trades and training drawdown no greater than 10%; the selection score is net return minus 0.75 times maximum drawdown.
- The fold's selected strategy is then run on the next untouched window. Signals before that window are excluded from trade execution; prior candles are retained only for indicator warm-up and timeframe context.
- Both folds must select the same strategy.

## Out-of-sample pass requirements

Each OOS fold must have at least two trades, positive net return after fee/spread/slippage assumptions, maximum drawdown no greater than 5%, and profit factor above 1 (or positive winners without any losing trades). The compounded OOS return minus 0.75 times worst-fold drawdown must also be positive.

If a fold fails, the strategy selection changes across folds, or history is insufficient, the pair is rejected/marked insufficient. Market-wide selection recommends no trade when no pair/strategy passes every gate.

## API

GET /api/v1/selection/market-wide?max_pairs=5&candle_limit=1000

The endpoint refreshes Bitbank pair catalogue/status/tickers; applies existing scanner filters; evaluates up to five eligible pairs; uses current pair-specific taker fee metadata where available; otherwise uses the configured fallback fee; loads stored closed 1m/5m/15m history; and runs at most two pair jobs concurrently.

The response contains fold-level training/OOS date ranges, training strategy selection, OOS returns, trade counts, drawdown, profit factor, rejection reasons and final selected/no-trade state.

## Guardrails and limitations

This is historical model selection, not a forecast or calibrated probability. A 60-bar OOS minimum is an engineering floor, not statistical certainty; results with only minimum trade counts are weak evidence. Multiple pair and strategy testing may still overfit even with walk-forward splits. Historical news is not applied because a timestamp-complete historical news archive is unavailable. The endpoint does not submit paper or live orders. Live trading remains disabled.
