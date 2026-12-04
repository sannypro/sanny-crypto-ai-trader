# Phase 6.8 — Conservative Walk-Forward Strategy Selection

## Purpose

Do not pick a strategy because one historical backtest looks best. The selector only names a candidate after repeated chronological out-of-sample (OOS) tests. A failed or incomplete validation returns NO TRADE.

## Data and split policy

- Uses closed 1m, 5m and 15m candles for the same Bitbank JPY spot pair.
- Minimum history: 6,000 closed 1-minute training candles plus five non-overlapping 720-candle (12-hour) OOS windows: at least 9,600 closed 1m candles overall. The same observation window also requires at least 1,920 closed 5m candles and 640 closed 15m candles, with at least 9,585 minutes of common time overlap across all three frames. The 5m and 15m frames are loaded independently and deduplicated by candle timestamp/revision.
- The training window expands after every OOS fold. Each fold's training strategy choice is made without using that fold's future test candles.
- Higher-timeframe candles are included only if their close timestamp is at or before the respective train/test boundary.
- Four fixed strategy families are tested: trend_pullback, confirmed_breakout, mean_reversion and dip_buying. There is no parameter-grid search in this stage.
- PBO and Deflated Sharpe Ratio are not reported as measured; the current strategy trial set and return-history design do not support a calibrated estimate.

## Training qualification

Each training-selected strategy must have:
- at least 12 closed trades;
- positive net return after modeled taker fees, slippage and spread;
- maximum drawdown no greater than 6%;
- a finite, measured profit factor of at least 1.05. An undefined profit factor (for example, no losing trades in the sample) fails closed rather than being assumed to be infinite.

A ranking score subtracts 0.75 times training max drawdown from net return. The score is used only to pick between the four fixed candidates in the training window, never to rank future performance.

## OOS and stress qualification

Each of the five OOS windows is evaluated with the strategy selected from its preceding training window. Each OOS fold must have:
- at least 5 trades;
- positive net return after costs;
- max drawdown no greater than 3%;
- effective profit factor at least 1.05;
- a flash-crash stop-gap stress result with max drawdown no greater than 6% and return no worse than -2.5%.

The pair/strategy can pass only when at least four of five folds pass, at least four folds have positive net return, at least 25 OOS trades exist in total, the same strategy is selected in 100% of training folds, compounded OOS return is positive, and aggregate OOS/stress drawdown limits pass.

## Market-wide endpoint

GET /api/v1/selection/market-wide?max_pairs=3&candle_limit=12000

The scanner ranks live Bitbank JPY spot pairs by observable market-data quality. The selector then researches up to the three highest-ranked eligible pairs with enough stored history. It uses pair-specific taker fee metadata when available. A missing history, invalid frame, unavailable stress result or failed criterion prevents selection.

## Safety and interpretation

- No account access, order placement, or live trading.
- Historical news filtering is not applied because there is not yet a reliable time-versioned news archive for each historical decision point.
- The emergency kill switch and portfolio risk controls remain separate.
- A June 2026 peer-reviewed cryptocurrency microstructure study using more than three million minute observations across six major assets on Binance reported severe overfitting under leakage controls and no strategy surviving realistic exchange fees in its tested setup. Its venue/assets are not Bitbank, so it is a cautionary external result, not a Bitbank performance estimate. We therefore evaluate each Bitbank pair separately and do not assume a signal transfers across assets. (Pindza, *Microstructure alpha: hierarchical learning and cross-asset transfer in cryptocurrency markets*, Frontiers in Blockchain, 11 June 2026, https://doi.org/10.3389/fbloc.2026.1811716.)
- Bailey et al. (2017) proposed combinatorially symmetric cross-validation to estimate probability of backtest overfitting; Bailey and López de Prado (2014) developed the Deflated Sharpe Ratio to adjust for selection bias and non-normal returns.
- An August 2026 SSRN working paper (not yet peer-reviewed) comparing naïve with nested walk-forward crypto-factor evaluation over 137 Binance perpetual contracts reports materially inflated naïve Sharpe estimates and poor post-deflation results. Its venue and contract types differ from Bitbank spot, so it is evidence of model-selection risk, not a Bitbank forecast. These are not computed in this release; the API explicitly reports both flags as false. (https://doi.org/10.21314/JCF.2016.322; https://ssrn.com/abstract=2460551.)
- The thresholds are conservative engineering gates, not statistically optimized guarantees. A selector pass is permission to continue paper-forward validation only, never proof of profitability or zero future losses.
- If no pair clears every gate, the only valid result is NO STRATEGY PASSED / NO TRADE.


## Cross-pair selection and compute controls

OOS results are used as qualification gates, not as a leaderboard. If multiple pairs pass, the selector uses their pre-validation Bitbank scanner rank (which measures live spread/liquidity/freshness) as the deterministic tie-breaker rather than selecting the highest OOS return. All five folds must select the identical strategy family (100% consistency); a strategy switch across folds means no selection. Rolling market-intelligence context is bounded to the latest 250 closed candles per timeframe; this covers the longest current EMA warm-up plus ADX/volatility/volume lookbacks while avoiding repeated full-history recalculation.


## Building the historical sample

Bitbank's public candlestick API accepts a calendar date for 1m, 5m and 15m candles and returns OHLCV rows with Unix-millisecond timestamps. The repository exposes a bounded backfill route:

    POST /api/v1/market/bitbank/backfill/{pair}?start_date=YYYYMMDD&end_date=YYYYMMDD

It fetches all three required intervals, sequentially, with 150 ms spacing between requests (about 6.7 requests/second, below Bitbank's documented normal 10 QUERY requests/second), and caps one request at 14 calendar days. The route is disabled unless BACKFILL_ADMIN_TOKEN is configured, and every call must include the matching X-Backfill-Token header. The selector also requires common 1m/5m/15m time coverage and rejects stale or gapped histories before strategy tests begin. Repeated runs are deduplicated by the stable historical candle event ID. API date failures and empty responses are surfaced in the response; a partial backfill must not be treated as complete history.

Official sources:
- Bitbank Public API — candlestick endpoint and date format: https://github.com/bitbankinc/bitbank-api-docs/blob/master/public-api.md
- Bitbank REST API — normal QUERY rate limit guidance: https://github.com/bitbankinc/bitbank-api-docs/blob/master/rest-api.md

For a fresh database, backfill at least seven continuous days, then inspect the stored 1m/5m/15m coverage before invoking the selector. An 8-day range is preferable to the bare mathematical minimum to provide a modest data margin. The endpoint itself only reports ingestion counts; it does not claim the strategy can trade or that the fetched history is fully gap-free.


## Historical-candle retention

Trade aggregation maintains open candles in memory but persists only completed bars. Repository backtest queries also filter out historical open-candle revisions before applying per-timeframe row limits. This avoids a high-frequency stream filling the database with every update to the same live candle and starving the closed-candle history required by walk-forward tests. Historical REST candles are accepted only when their full interval has ended at evaluation time.


## Readiness endpoint

GET /api/v1/selection/data-readiness/{pair}

This read-only endpoint reports observed closed candles per timeframe, 1m latest age, large candle gaps and blocking reasons. It reports ready only when the minimum 9,600 1m / 1,920 5m / 640 15m coverage is present, frames are monotonic and gap-bounded, and the latest 1m candle is no more than five minutes old. A ready response is only a historical data precondition; the market-wide selector still runs its independent strategy, OOS and stress gates.


### Keeping the latest data fresh

The historical backfill alone does not keep the data current. After backfilling prior dates, refresh today's closed candles for all three intervals through the existing public routes:

- GET /api/v1/market/bitbank/candlesticks/{pair}?interval=1min&date=YYYYMMDD
- GET /api/v1/market/bitbank/candlesticks/{pair}?interval=5min&date=YYYYMMDD
- GET /api/v1/market/bitbank/candlesticks/{pair}?interval=15min&date=YYYYMMDD

Alternatively, enable the Bitbank public stream for the selected pairs and verify that the latest 1m closed candle continues to update. The readiness endpoint enforces a five-minute latest-1m freshness limit; historical data ending yesterday will not pass by itself.


## Paper ledger foundation

The paper ledger is initialized with a configurable virtual JPY balance (PAPER_INITIAL_CASH_JPY, default 100,000 JPY). It persists accounts, market-fill orders, individual fills, open spot positions and signed cash-ledger entries. A BUY debits notional plus fee and adds the fee to position cost basis. A SELL credits proceeds net of fee and realizes P&L against the fee-inclusive average entry cost. Order, fill, position, account balance and ledger updates are written in one database transaction. An idempotency key prevents a repeated paper fill from changing cash or quantity twice; reusing a key with a different fill is rejected.

GET /api/v1/paper/portfolio is read-only. This foundation does not yet generate paper orders from strategy signals, simulate order-book execution, schedule forward tests, or send any exchange order. The fill repository method is intended to be called only by a later paper execution service after market-data and risk validation. Reported virtual cash is not marked-to-market equity.


## Order-book paper-fill simulation

The internal PaperExecutionSimulator estimates a full marketable paper fill by walking the current visible ask levels for BUY or bid levels for SELL. It returns quantity-weighted average price, notional, fee, slippage versus the best executable top-of-book price, book age and each consumed price level. It fails closed on missing, stale or future-dated books, invalid/empty/locked/crossed depth, circuit-break depth flags, insufficient full-fill quantity or slippage above the configured bound.

This is a snapshot simulation, not a guaranteed fill. It does not model queue priority, cancellations, network latency or intervening market movement. The simulator is internal and read-only: it cannot submit exchange orders and does not write to the paper ledger. The next integration stage must bind it to strategy approval, fresh news/market checks and portfolio risk before a simulated fill can be recorded.


## Phase 6.8.3 — Risk-integrated paper entry

POST /api/v1/paper/execute accepts only a pair, a deterministic strategy family and a required idempotency key. It does not accept portfolio balances, risk figures or requested quantity from the caller. The service loads current public JPY tickers, a fresh order-book snapshot, current pair metadata/status and the stored strategy/news research report. It blocks entries unless the requested candidate is approved, all three closed-candle timeframes and ticker marks are fresh, the news guard is clear, order-book microstructure is ready, and the ledger-derived portfolio passes the configured risk engine.

The risk engine sizes quantity. The paper fill simulator then walks current visible ask depth, estimates the single-entry fill and fee, and the risk gate rechecks against actual simulated VWAP/slippage. If the revised risk cap reduces quantity, the simulator reprices the smaller quantity and rechecks; non-convergence blocks the entry. Only a stable final approval reaches the transactional paper ledger. Duplicate idempotency keys return the existing order for the same pair/strategy and reject conflicting reuse.

Paper daily-loss sessions are anchored to the first risk evaluation on each Asia/Tokyo calendar day. Equity is virtual cash plus fresh mark-to-market value of open positions; missing position marks block execution. Consecutive-loss state is derived from persisted realized SELL exits. This stage enables request-triggered paper BUY entries only: no background scheduler, automatic stop/target exits, SELL endpoint, private API, signed request or live order submission is added.


## Phase 6.8.4 — Persistent paper position management

Paper entries now persist stop-loss, take-profit, trailing-stop distance, high-water mark, lot step and minimum lot in a separate `paper_position_controls` table. This is additive to the existing position table so deployments with existing ledger data can create the new table via SQLAlchemy metadata initialization without dropping open positions. The entry fill and exit controls are committed in the same transaction.

POST /api/v1/paper/manage checks open positions against fresh JPY ticker marks. A mark at or below the effective stop closes the remaining position; the effective stop is the higher of the strategy stop and the high-water-mark trailing stop. A first take-profit touch closes 50% rounded down to the exchange lot step, unless that would leave an untradeable remainder, in which case the position is closed in full. Remaining quantity continues to be protected by the trailing stop. Every exit uses a fresh public order-book snapshot, microstructure validation and the paper SELL simulator before the ledger writes the reduce-only fill. The realized SELL P&L and target-trigger state are recorded transactionally. Duplicate target claims are rejected atomically.

The manager is request-triggered in this phase; it is not yet a continuously running background scheduler. It never submits a live order, and an exit snapshot simulation is not a guaranteed exchange fill. Restart recovery is through the persisted controls and open-position ledger, not in-memory state.


## Phase 6.8.5 — Restart-safe paper position scheduler

The FastAPI lifespan starts a paper-position scheduler when `PAPER_POSITION_SCHEDULER_ENABLED=true`, `TRADING_MODE=paper`, and `LIVE_TRADING_ENABLED=false`. It runs the persisted position manager immediately and then at the configured interval. Transient market-data or database errors are logged and do not permanently stop the scheduler loop. Graceful app shutdown signals the loop and waits for its active management pass to finish before closing clients and the shared database engine.

A `paper_worker_leases` table provides an atomic shared-database lease for the position-management worker. Only one worker can claim a valid lease at a time; a crashed worker's lease expires and can be reclaimed. Lease ownership is checked on renew/release, and only the current owner can release it. This coordination works across application workers only when they share the same database. Multiple hosts must use one shared database (for example, PostgreSQL); independent local SQLite files do not coordinate workers.

`GET /api/v1/paper/scheduler` reports local loop status, last run timestamps, failures, and shared lease ownership. The scheduler only manages existing paper positions and creates simulated SELL fills. It does not open new positions, sign exchange requests, or enable live trading.


## Phase 6.8.6 — Autonomous paper entry and performance reporting

The existing shared-lease paper-position worker now also runs a persistent autonomous entry job on a separate cadence. Every scheduler tick continues stop/target/trailing-stop management; the market-wide entry job runs only when its database-persisted interval is due. It refreshes the Bitbank JPY universe, applies scanner quality filters, evaluates up to the configured number of pairs with the existing expanding walk-forward selector, and submits at most one selected pair/strategy to the existing paper execution service. Selection must explicitly return `status=selected`, `no_trade_recommendation=false`, and a matching candidate in `state=passed`. Any other result is NO TRADE. Entry then repeats the fresh-ticker, closed-candle, news, microstructure and portfolio-risk checks already enforced by the paper execution service.

The auto-entry cadence defaults to one hour and is stored in `paper_scheduler_jobs`, so a server restart does not reset the minimum interval. The scheduled entry job runs under the same shared worker lease and heartbeat as position management. It creates no more than one entry per cycle and uses an interval-bucket idempotency key. It never calls an exchange order endpoint.

`GET /api/v1/paper/performance` reports ledger-derived cash, equity, realized and unrealized P&L, return, fees, turnover, win rate, profit factor and open positions. Unrealized P&L requires fresh ticker marks for every open position; if any mark is missing, stale or future-dated, the endpoint fails closed rather than presenting a misleading equity figure. Realized exit statistics count SELL fills (including partial exits), not completed round trips. Profit factor is null when there are no realized losses.

Autonomous paper entry is enabled by default only in paper mode and only while live trading is disabled. It does not imply that the deployment has completed; after deployment, verify `GET /api/v1/paper/scheduler` and `GET /api/v1/paper/performance`. No real-money order is submitted.


### Scheduled runner readiness parity

The GitHub Actions runner uses the exact same `SelectionDataReadiness` check as the selector when deciding whether a pair's historical backfill is complete. This includes the 9,600 / 1,920 / 640 closed-candle minimums, monotonic OHLC-valid frames, gap limits, 9,585-minute common overlap, and a fresh latest 1-minute close. Candle counts alone are never labelled as walk-forward-ready.
