# Sanny Crypto AI Trader

A safety-first cryptocurrency research and paper-trading platform. Initial exchange target: Bitbank. Initial market: JPY spot. Live trading is disabled by default.

## Phase 6 — Research-first short-term spot system

- 6.1 Volatility research: macro/news shocks, liquidity gaps, liquidation cascades, sentiment spillovers and cross-asset contagion.
- 6.2 News intelligence: RSS/Atom ingestion, provenance, timestamps, duplicate grouping, event/impact triage and asset mentions. Labels are heuristic, not verified facts.
- 6.3 Dynamic market scanner: discovers Bitbank JPY spot pairs and filters exchange status, enablement, ticker freshness, turnover and spread.
- 6.4 Microstructure: order-book depth, spread, imbalance, snapshot quality and hypothetical buy/sell slippage.
- 6.5 / 6.14 Strategy research: four long-only families — trend pullback, confirmed breakout, mean reversion and dip buying — from closed 1m/5m/15m candles, with fee, spread, slippage, news and risk gates.
- 6.6 Portfolio risk: stop-distance position sizing, 0.5% planned risk per entry, daily loss lock, position/exposure limits, trade caps, losing-streak cooldown and emergency kill switch. Portfolio snapshots are supplied to the evaluator; no account balance or order execution is connected.
- 6.7 Backtesting: historical closed-candle replay with next-bar-open entries, realistic cost assumptions, stop/target exits, cash and buy-and-hold benchmarks and stress tests. Historical news filtering is unavailable because no timestamp-complete news archive exists.
- 6.8 Walk-forward selection: strategy selection occurs on past training windows and is tested on five expanding out-of-sample folds. At least four folds must clear net-return, trade-count, drawdown and profit-factor hurdles; the same strategy must remain stable across folds and the flash-crash stress gate must pass. Eligible pairs are sourced dynamically from the Bitbank scanner. If no strategy passes, the output recommends no trade.

## API

    POST /api/v1/news/ingest
    GET  /api/v1/news/articles?limit=50
    GET  /api/v1/scanner/bitbank/jpy?limit=50
    GET  /api/v1/microstructure/bitbank/jpy?notional_jpy=10000&limit=10
    GET  /api/v1/strategy/research/btc_jpy?limit=200
    GET  /api/v1/risk/controls
    POST /api/v1/risk/evaluate
    GET  /api/v1/backtest/run/btc_jpy?strategy=trend_pullback
    GET  /api/v1/selection/data-readiness/btc_jpy
    GET  /api/v1/selection/market-wide?max_pairs=200&candle_limit=12000
    GET  /api/v1/paper/portfolio
    POST /api/v1/market/bitbank/backfill/btc_jpy?start_date=YYYYMMDD&end_date=YYYYMMDD

## Quick start

    python -m venv .venv
    source .venv/bin/activate
    python -m pip install -e '.[dev]'
    cp .env.example .env
    uvicorn sanny_crypto.main:app --reload

Keep TRADING_MODE=paper and LIVE_TRADING_ENABLED=false. Configure news, scanner, cost and risk limits in .env. Never commit .env or real API keys.

## Tests and limitations

    ruff check .
    pytest

CI uses mocked exchange/news transports and synthetic/local SQLite data. A green CI run verifies code and test contracts, not live Bitbank connectivity, news continuity, Gemini availability or profitability. No Phase 6 feature submits or cancels exchange orders. No trading system can guarantee zero losses.


Phase 6.8 applies expanding-window walk-forward strategy selection across scanner-eligible Bitbank JPY spot pairs. It requires five chronological, non-overlapping OOS folds, a stable strategy choice, minimum trade counts, positive net OOS returns, finite measured profit-factor limits, common 1m/5m/15m data coverage, drawdown limits and a flash-crash stop-gap stress check. The autonomous paper-entry path compares every scanner-eligible Bitbank JPY spot pair, with a hard configured capacity of 200; if the scanner catalogue is truncated or eligible count exceeds capacity, it fails closed instead of selecting from a partial set. PBO/Deflated Sharpe are not claimed as computed, historical news is not used in backtests, and any failed/incomplete evidence returns NO TRADE. A pass only permits paper-forward validation.


## Historical candle backfill for validation

The selector's current readiness gate requires at least 9,600 closed 1-minute, 1,920 closed 5-minute and 640 closed 15-minute candles, plus valid OHLC, monotonic timestamps, bounded gaps, 9,585 minutes of common overlap and a fresh latest 1-minute close. The scheduled runner now calls the same readiness evaluator as the selector; candle counts alone do not mark a pair ready. The bounded backfill endpoint fetches all three timeframes serially, uses 150 ms request spacing, is limited to 14 calendar days per request, and requires the X-Backfill-Token header:

    POST /api/v1/market/bitbank/backfill/btc_jpy?start_date=20261126&end_date=20261203

Set BACKFILL_ADMIN_TOKEN (at least 32 random characters) in Render Environment Variables and send the same value in the X-Backfill-Token header. Without the token, backfill is disabled. Choose actual past dates; the example is illustrative. The endpoint reports partial errors and uses stable event IDs so reruns deduplicate already stored historical candles. A completed response confirms ingestion, not that every timeframe passed the selector's later continuity and coverage checks.


After backfill, refresh today's 1m, 5m and 15m candles using GET /api/v1/market/bitbank/candlesticks/{pair}?interval=...&date=YYYYMMDD, or enable the public stream for that pair. Data-readiness requires the latest closed 1m candle to be no more than five minutes old. Old historical data alone will not pass.


## Phase 6.8.1 — Paper ledger foundation

The paper ledger provisions a virtual JPY account using PAPER_INITIAL_CASH_JPY (default 100,000 JPY), stores open positions, simulated market-fill records and an immutable cash-movement history, and exposes a read-only portfolio snapshot at GET /api/v1/paper/portfolio. BUY fills debit notional plus fee; SELL fills credit notional less fee and realize P&L against fee-inclusive average entry cost. Fill recording is transactional and idempotent. Insufficient cash and overselling are rejected without partial writes.

This phase adds the ledger foundation only. It does not create paper orders from market signals, estimate order-book fills, run a paper-forward scheduler, or send exchange orders. The fill-recording method is an internal repository boundary for the next paper execution stage. The reported account balance is virtual cash; position value is not marked to market.


## Phase 6.8.2 — Order-book paper-fill simulator

The internal PaperExecutionSimulator walks visible asks for BUY and bids for SELL, calculates a full-fill VWAP, fee and slippage against the top executable price, and rejects stale/future books, invalid or crossed books, circuit-break depth, insufficient displayed quantity and slippage above the configured limit. It is a deterministic snapshot model only. It does not account for queue priority, cancellations, latency or market movement, and it neither sends an exchange order nor writes a fill to the ledger.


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

The existing shared-lease paper-position worker now also runs a persistent autonomous entry job on a separate cadence. Every scheduler tick continues stop/target/trailing-stop management; the market-wide entry job runs only when its database-persisted interval is due. It refreshes the Bitbank JPY universe, applies scanner quality filters, evaluates every eligible pair up to the configured hard capacity of 200 through Gemini and Python, and submits at most one selected pair/strategy to the existing paper execution service. The scheduled one-shot runner uses the same 200-pair capacity. Selection must explicitly return `status=selected`, `no_trade_recommendation=false`, and a matching candidate in `state=passed`. Any other result is NO TRADE. Entry then repeats the fresh-ticker, closed-candle, news, microstructure and portfolio-risk checks already enforced by the paper execution service.

The auto-entry cadence defaults to one hour and is stored in `paper_scheduler_jobs`, so a server restart does not reset the minimum interval. The scheduled entry job runs under the same shared worker lease and heartbeat as position management. It creates no more than one entry per cycle and uses an interval-bucket idempotency key. It never calls an exchange order endpoint.

`GET /api/v1/paper/performance` reports ledger-derived cash, equity, realized and unrealized P&L, return, fees, turnover, win rate, profit factor and open positions. Unrealized P&L requires fresh ticker marks for every open position; if any mark is missing, stale or future-dated, the endpoint fails closed rather than presenting a misleading equity figure. Realized exit statistics count SELL fills (including partial exits), not completed round trips. Profit factor is null when there are no realized losses.

Autonomous paper entry is enabled by default only in paper mode and only while live trading is disabled. It does not imply that the deployment has completed; after deployment, verify `GET /api/v1/paper/scheduler` and `GET /api/v1/paper/performance`. No real-money order is submitted.


## Phase 6.8.7 — Gemini-first market analysis and Python confirmation

Autonomous paper entry now follows a strict two-stage analysis order. First, Gemini receives a bounded snapshot of the scanner-eligible pair: current Bitbank JPY ticker, public order-book levels, recent closed 1m/5m/15m candles and recent relevant news. Gemini returns a structured descriptive market thesis (bias, trend, momentum, volatility/news/liquidity risk, uncertainty and data gaps). It does not return orders, entry/exit timing, targets, stops or position sizing.

A non-abstaining assessment with complete data and acceptable risk proceeds to Python. Bearish, neutral, range or mixed market direction is not by itself a veto: the four Python strategy families may independently research suitable conditions. Extreme/unknown volatility, unsafe liquidity/news risk, abstention, data gaps or unavailable order-book data still block the candidate. The Python strategy research service then independently recalculates its multi-timeframe indicators and checks the long-only strategy rules and deterministic news guard. The walk-forward selector must still select the same Python-approved pair/strategy, and the existing fresh ticker, closed-candle, order-book, microstructure, portfolio-risk and paper-ledger gates run again before a simulated fill.

Gemini missing configuration, provider errors, malformed JSON, unclear/conflicting analysis or a failed Python check means NO TRADE. Gemini output cannot override Python rules, walk-forward qualification, risk controls or the paper execution simulator. The scheduler's status response exposes the Gemini assessments and Python validation summaries for the latest cycle. The legacy intelligence-interpret endpoint remains an on-demand explanation of deterministic analytics; the autonomous scheduler now uses the separate Gemini-first flow.


## GitHub Actions paper runner

See [Phase 6.9 — Supabase persistence and GitHub Actions paper runner](docs/PHASE_6_9_GITHUB_ACTIONS_PAPER_RUNNER.md) for the dedicated Supabase database setup, required repository secrets, scheduled paper-cycle workflow, historical candle bootstrap and runtime safety limits. GitHub Actions scheduling is best-effort and is paper-only, not a real-time live-trading service.

## Phase 6.9.1 — Resumable historical backfill

The GitHub Actions paper runner now checkpoints historical candle ingestion per pair, completed date and timeframe in the existing scheduler-job table. Each cycle attempts at most 18 new tasks; already completed tasks are skipped, while empty, partial and failed tasks can retry after 15 minutes. Today's candles are refreshed separately, and the selector's full closed-candle and walk-forward gates remain unchanged. The runner and selector share the exact same history-readiness evaluator.

See [Phase 6.9.1 — Resumable historical candle backfill](docs/PHASE_6_9_1_RESUMABLE_BACKFILL.md). This remains paper-only and does not submit exchange orders.

## Phase 6.9.2 — Fair retry scheduling for historical backfill

The resumable backfill scheduler now prioritizes tasks that have never been attempted before retrying previously attempted tasks. Once the initial backlog has been visited, retries are ordered by oldest prior start time, with the original task order as a deterministic tie-breaker. This prevents a persistently failing early task from repeatedly consuming the bounded per-cycle task budget while later pairs, dates or timeframes remain untouched.

The change is additive: it uses the existing `paper_scheduler_jobs` checkpoints, preserves the per-task retry interval and stale-worker recovery rules, and does not alter paper cash, order execution or the walk-forward history requirements. Tests verify that new tasks are serviced before repeatedly failing tasks and that failures remain retryable afterward. No live exchange orders are enabled.

## Phase 6.10 — Gemini provider failure diagnostics

The Gemini-first paper entry pipeline retains safe provider diagnostics when analysis fails: the SDK exception class and an HTTP status code when available. It does not persist or return the provider response body, API key, request headers or credentials. The paper cycle remains fail-closed: a Gemini provider failure is NO TRADE and Python strategy evaluation and paper execution are not called for that candidate.

The configured `gemini-3.8-flash` identifier is retained; it is a stable Google model ID. This phase does not switch models or alter trading cadence, balances, risk limits or live-trading settings.


## Phase 6.10.1 — Bounded Gemini transient-failure retry

The Gemini primary market-analysis request retries once, after a one-second delay, only for transient HTTP statuses 408, 500, 502, 503 and 504. Each attempt uses and closes its own provider client. Authentication/configuration failures, invalid requests and rate limits (including HTTP 429) are not retried. A repeated failure remains NO TRADE, with Python confirmation and paper execution blocked. The retry is read-only and does not alter the one-hour entry interval, risk limits, paper balance, order path or live-trading-disabled setting.

See [Phase 6.10.1 — Bounded retry for transient Gemini failures](docs/PHASE_6_10_1_GEMINI_TRANSIENT_RETRY.md).
## Phase 6.11 — Private paper-entry decision audit

Every completed autonomous paper-entry cycle now writes a bounded decision audit to the private \`paper_entry_decision_audits\` table. It records Gemini assessments, Python validation summaries, selector outcome, safe execution result and rejection reasons, without storing raw provider responses, prompts, API keys or credentials. PostgreSQL RLS is enabled by the existing metadata initializer, and no public Data API grants or HTTP read endpoint are added.

See [Phase 6.11 — Private paper-entry decision audit](docs/PHASE_6_11_PAPER_DECISION_AUDIT.md). Audit persistence is best-effort and does not change a completed paper execution result, risk controls, cadence, virtual cash or live-trading-disabled settings.


## Phase 6.12 — Paper decision and performance analytics

Phase 6.12.1 verified the Supabase paper-account and private-audit baseline. Phase 6.12.2 added fee-aware ledger reconciliation tests; Phase 6.12.3 links private decisions to paper orders and fills; Phase 6.12.4 adds bounded daily JST and all-time decision aggregates, including NO TRADE rate, selected strategies, fill conversion and rejection reasons. At Phase 6.12, realized exits were reported at account level only. Phase 6.16 adds FIFO lot-level strategy attribution for new paper fills; legacy exits remain unattributed rather than being retroactively inferred. GitHub Actions CI run #247 passed Ruff and all 226 tests. See the [Phase 6.12 roadmap](docs/PHASE_6_12_PAPER_DECISION_PERFORMANCE_ANALYTICS.md), [Phase 6.12.2 verification](docs/PHASE_6_12_2_LEDGER_RECONCILIATION_TESTS.md), [Phase 6.12.3 attribution verification](docs/PHASE_6_12_3_DECISION_TO_FILL_ATTRIBUTION.md), and [Phase 6.12.4 analytics verification](docs/PHASE_6_12_4_PRIVATE_DECISION_ANALYTICS.md).

The underlying audit rows remain private in Supabase; no public audit endpoint was added. For visibility, each GitHub Actions paper-run now writes a readable Markdown report to that run's **Summary** tab. Open **Actions → Crypto paper scheduler → latest run → Summary** to see account cash/equity (when fresh marks are available), paper orders/fills/positions, daily and all-time decisions, NO TRADE reasons, Gemini's bounded thesis, Python validation and market-data/backfill readiness. The report contains no credentials or raw prompts. These changes do not alter virtual cash, order execution, risk controls, the hourly auto-entry cadence or the live-trading-disabled configuration.


## Phase 6.12.6 — Gemini Flash-Lite fallback and audit visibility

Primary model: `GEMINI_MODEL` (current paper workflow: `gemini-3.8-flash`). Fallback: `GEMINI_FALLBACK_MODEL` (default: `gemini-3.5-flash-lite`). On primary provider or structured-output errors, the interpreter attempts the Lite fallback after the bounded primary retry. Successful analysis identifies the exact model and whether fallback was used in the private paper decision audit and GitHub Actions Summary. If both models fail, the decision fails closed as NO TRADE. The fallback does not bypass Python, walk-forward, news, microstructure or portfolio-risk gates.

The next milestone is controlled paper-forward evidence: verify fallback on a naturally due hourly decision, reconcile private audits with the paper ledger, and review reliability on a sufficiently large out-of-sample paper sample. Do not shorten the one-hour entry interval or force a paper fill. Keep `TRADING_MODE=paper` and `LIVE_TRADING_ENABLED=false`.


## Phase 6.13.1 — Gemini model reliability analytics

The paper report now includes bounded recent counts of Gemini model assessments, decisions with primary-model output, decisions that used the configured fallback, and the fallback decision rate. These metrics are derived from the private decision-audit sample (maximum 500 rows per period) and expose a completeness flag. When no successful model metadata exists, fallback rate is undefined rather than reported as 0%. They are descriptive operational metrics only; they do not forecast returns or bypass trading gates.

## Recent closed-candle refresh

Set `MARKET_DATA_CANDLE_REFRESH_ENABLED=true` to periodically fetch the current day's public Bitbank candles for configured JPY pairs (1m, 5m and 15m). Each pass ingests only fully closed candles in the configured lookback window (default four hours), with bounded request spacing and stable event-ID deduplication. This fills short market-data gaps; it does not fabricate candles or create orders. Keep the setting enabled alongside the public transaction stream for paper-forward data readiness.

Configuration: `MARKET_DATA_CANDLE_REFRESH_INTERVAL_SECONDS=60` and `MARKET_DATA_CANDLE_REFRESH_LOOKBACK_SECONDS=14400`. If any timeframe remains stale, gapped, or incomplete, walk-forward selection continues to return no trade.



## Paper activity dashboard

Open `/dashboard` on the deployed API service. Dashboard access uses the password you set for the private dashboard and a short-lived secure browser session; the password is stored as a salted hash in the database. On a fresh, uninitialized deployment only, first-time password setup also requires the server-side `PAPER_DASHBOARD_SETUP_TOKEN` (at least 32 random characters) in the `X-Dashboard-Setup-Token` request header. Never put this bootstrap token in the repository or browser source. An already initialized dashboard continues to use its existing password; it does not need to be reset.

The dashboard refreshes paper portfolio/performance and displays bounded decision audits, structured Gemini assessments, independent Python validations, rejection reasons and execution summaries. The Position activity timeline shows recent ledger BUY/SELL fills and the latest position-manager HOLD/SELL check, including its reason and stop/remaining-quantity context. HOLD entries are only the latest scheduler snapshot, not a durable historical event log. Missing fields are shown as unavailable rather than inferred. Keep `TRADING_MODE=paper` and `LIVE_TRADING_ENABLED=false`; the dashboard is read-only and does not submit trades. See [Phase 6.30 implementation and limits](docs/PHASE_6_30_POSITION_ACTIVITY_TIMELINE.md).


## Phase 6.13.3 — Multi-provider AI failover

Autonomous market-context analysis now uses this bounded provider order:

1. Gemini primary model, followed by the configured Gemini Flash-Lite fallback.
2. OpenRouter `openrouter/free` (provider-selected free model).
3. Groq models are reserved for later activation and are disabled by default. Set `GROQ_FALLBACK_ENABLED=true` to enable Groq fallback.

OpenRouter uses `OPENROUTER_API_KEY`. Groq uses one `GROQ_API_KEY` for both models when explicitly enabled. Missing optional keys are skipped. The OpenAI-compatible providers have a bounded request timeout and must return JSON that validates against the exact same `GeminiPrimaryMarketAnalysis` contract. A timeout, HTTP error, malformed JSON or schema mismatch advances to the next configured provider. Provider response bodies and credentials are not persisted. If every configured provider fails, the cycle returns NO TRADE.

A successful fallback only supplies descriptive market context. The independent Python strategy checks, walk-forward selector, fresh-market-data checks, microstructure simulator, portfolio risk engine and paper ledger remain mandatory. The hourly entry cadence and live-trading-disabled setting are unchanged. Store API keys in Render Environment Variables and matching GitHub Actions repository secrets for the scheduled paper runner; never commit them to Git. Optional settings are listed in `.env.example`.

OpenRouter Free is rate-limited (currently 20 requests/minute and 50/day for free-model variants on the basic free tier); failed attempts may count toward the daily limit. Groq model availability and quotas depend on the account and can change. This integration does not promise unlimited free inference or trading profitability.


## Phase 6.16 — FIFO position lots and strategy-level realized P&L

The paper ledger now has a dedicated FIFO lot per BUY. SELL fills allocate quantity, entry cost basis and sell fees across the lots they consume. Account-level exits are still counted per SELL order; strategy-level outcomes are grouped by strategy and SELL order. Existing positions are migrated as unattributed legacy lots because their historical entry-by-entry composition cannot be reconstructed safely. See [Phase 6.16 implementation and verification gates](docs/PHASE_6_16_FIFO_POSITION_LOTS.md). This accounting change is paper-only and does not demonstrate profitability or enable live trading.

## Phase 6.19 — Full-universe decision explorer

Audit storage no longer truncates Gemini and Python evidence to three coins, and the dashboard now maps market-data blocker reasons back to their pair. Every eligible pair with recorded evidence can be shown as AI-reviewed, Python-rejected, or data-pending/not-evaluated; missing candle history is not labelled as an AI rejection. See [Phase 6.19 implementation](docs/PHASE_6_19_FULL_UNIVERSE_DECISION_AUDIT.md). The 200-pair scan ceiling, hourly paper-entry cadence, full readiness/risk gates and live-trading-disabled setting are unchanged.

## Phase 6.18 — Pair-priority multi-timeframe backfill

The resumable historical-candle planner now prioritizes scanner-ranked pairs and interleaves 1m/5m/15m data per pair/date. This helps higher-ranked markets reach complete walk-forward readiness earlier while retaining the 18-task run budget, all freshness/continuity/quality gates and retry fairness. The runner also reads the full task checkpoint set in one database round-trip instead of issuing one query per candidate task. See [Phase 6.18 implementation](docs/PHASE_6_18_PAIR_PRIORITY_BACKFILL.md). This changes only historical-data scheduling; it does not relax trade gates or promise that a pair will qualify.

## Current production status — 2026-12-05

- Main includes Phase 6.14/6.15: four strategy families and full eligible Bitbank JPY-universe comparison up to 200 pairs, with fail-closed behavior for truncated or over-capacity universes.
- Render production service: `https://sanny-crypto-ai-trader.onrender.com`. GitHub Actions also runs a best-effort one-shot paper cycle every five minutes at UTC minutes 2, 7, 12, …; schedule delivery is not guaranteed.
- The autonomous entry analysis cadence remains one hour and is persisted in Supabase. Position management runs every 15 seconds while the Render process is awake; GitHub Actions adds a best-effort management pass on each scheduled run. Render Free can sleep, so this is not continuous or real-time stop monitoring.
- Paper account starting cash is ¥100,000. As of the last verified check on 2026-12-05 08:45 JST, orders=0, fills=0, open positions=0. Profitability is not yet demonstrated.
- Dashboard password hashes are stored in `paper_dashboard_credentials`; PostgreSQL RLS is enabled and Data API access for `anon`, `authenticated` and `PUBLIC` is revoked. The server-side application database connection remains responsible for login.
- No private Bitbank API adapter, account-balance reconciliation, signed order placement/cancellation, or live execution path is implemented. Live trading remains disabled. A week of paper results is a validation checkpoint, not automatic authorization for real funds.


## Supabase Egress & Database Reliability — Final Master Roadmap

The approved project roadmap is maintained in **[docs/EGRESS_DATABASE_RELIABILITY_ROADMAP.md](docs/EGRESS_DATABASE_RELIABILITY_ROADMAP.md)**.

**Target deadline:** 2027-01-06. The plan has seven stages:

1. Egress audit and root-cause analysis.
2. Database query optimization.
3. Dashboard API and frontend optimization.
4. Market-data/backfill optimization and verified Cloudflare R2 historical archive integration where justified.
5. Scheduler and background-worker reliability.
6. Intelligent caching and safe automatic cleanup.
7. Final validation, backup, fallback, and release.

**Target architecture:** Render remains the Python execution engine; Supabase stores only essential operational state and trading records; Cloudflare R2 is the optional private historical archive; exchange APIs provide fresh market data.

**Baseline snapshot (2026-12-07 read-only inspection):** database approximately 619 MB; `public.market_events` approximately 605 MB. These are storage measurements, not egress measurements. Egress reduction must be measured against the previous billing-cycle and current Usage breakdown; no percentage reduction is promised before Stage 1 establishes a baseline.

**Protected behavior:** Gemini/provider fallback, strategies and entry/exit rules, risk management, paper ledger/positions/fills, Bitbank integration, dashboard, authentication/RLS, GitHub Actions paper runner, and Render scheduler must remain functional. Keep `TRADING_MODE=paper` and `LIVE_TRADING_ENABLED=false`.

**Continuation / chat handoff:** In a new ChatGPT conversation, ask it to continue the *Supabase Egress & Database Reliability Roadmap* in this repository. It must read this README section and `docs/EGRESS_DATABASE_RELIABILITY_ROADMAP.md`, inspect the latest commits, stage reports, workflow runs, and current production state, identify the latest **verified** completed stage, then continue with the next incomplete stage. Do not repeat completed work, assume unverified stages are done, claim background work, or perform destructive production changes without backup, parity/restore verification, and explicit cutover approval.

**Current verified stage:** Stage 1 audit is complete with the prior-cycle billing-attribution limitation recorded in `docs/EGRESS_OPTIMIZATION_STAGE_1_AUDIT.md`. Stage 2 — Database Query Optimization remains in progress; do not repeat the existing 8-second candle cache, shadow-trade projection, hidden-tab polling pause, PostgreSQL readiness summary, or compact market-wide readiness work. **Stage 2.5 readiness SQL narrowing is complete and deployed:** PR [#127](https://github.com/sannypro/sanny-crypto-ai-trader/pull/127), commit `10ea73a2`, Render deployment `dep-dcb3jngae00c73elvlrg` Live at 2026-12-07 04:46:57 UTC. The new instance passed repeated `/api/v1/health` checks (200); startup confirmed `trading_mode=paper` and `live_trading_enabled=False`. Production `pg_stat_statements` observed 4 calls to the new query, mean 1,421 ms, max 1,465 ms. Old-query cumulative mean was 2,728 ms (64 calls), so do not treat this as a controlled before/after comparison. Old/new SQL result parity matched for `btc_jpy`, `astr_jpy`, and `atom_jpy` across all three intervals, including candle counts, timestamp ranges, and quality metrics. A two-pair batched-query experiment was slower (~4.13 s) and spilled ~2.7 MB to temp files, so batching was not adopted. The earlier one-pair planner experiment improved from ~1.64 s with ~4.3 MB temp spill to ~0.90 s warm-cache without spill. These are bounded query experiments, not a production-wide latency or egress reduction claim. Per-query readiness timing is visible in Render. **Stage 2.6 is complete and deployed:** PR [#129](https://github.com/sannypro/sanny-crypto-ai-trader/pull/129), commit `aa20a01a`, Render deployment `dep-dcb3rem7bikc73agto40` Live at 2026-12-07 05:03:07 UTC. New instance health returned repeated 200s; startup confirmed `trading_mode=paper` and `live_trading_enabled=False`. CI passed (Ruff + 433 tests), Tailwind build and secret-history audit passed. Auto-entry now reuses one 250-bar-per-timeframe closed-candle set for Gemini snapshot and Python strategy research, eliminating a second set of three candle-history reads per Python-approved pair; walk-forward's 12,000-candle path is unchanged. **Stage 2.7 is complete and deployed:** PR [#130](https://github.com/sannypro/sanny-crypto-ai-trader/pull/130), commit `1a7e06ac`, Render deployment `dep-dcb3tkm8bjmc739urjbg` Live at 2026-12-07 05:07:51 UTC. CI passed (Ruff + 435 tests), Tailwind build and secret-history audit passed. The new instance returned health 200 and startup confirmed paper mode/live trading disabled. Auto-entry now performs one ordered 200-article news read per cycle; Gemini gets the same first 50 rows and Python's news guard gets all 200. At three candidate pairs this reduces up to six news reads to one. This is query-count evidence, not a measured egress percentage. **Stage 2.8 is complete and deployed:** PR [#131](https://github.com/sannypro/sanny-crypto-ai-trader/pull/131), commit `16fc301a`, Render deployment `dep-dcb3vnm8bjmc739ut970` Live at 2026-12-07 05:12:10 UTC. CI passed (Ruff + 435 tests), Tailwind build and secret-history audit passed. News feed ingestion now inserts each feed's articles in one multi-row statement and touches existing duplicate timestamps in one bounded update only when needed; first-seen provenance and payload remain unchanged. The existing `pg_stat_statements` counters are cumulative and not a post-deploy comparison. **Stage 2.9 is complete and deployed:** PR [#132](https://github.com/sannypro/sanny-crypto-ai-trader/pull/132), commit `14e4e2c5`, Render deployment `dep-dcb435e7bikc73ah8jg0` Live at 2026-12-07 05:19:33 UTC. CI passed (Ruff + 440 tests), Tailwind build and secret-history audit passed. The new instance returned repeated health 200s and startup confirmed paper mode/live trading disabled. The processor now supports bounded multi-row Socket.IO trade batches with returned inserted IDs; quality-gate state is committed only after successful persistence, so failed writes remain retryable. The new multi-row trade statement has not yet been observed in production query stats; no runtime round-trip reduction is claimed. **Stage 2.10 is complete and deployed:** PR [#133](https://github.com/sannypro/sanny-crypto-ai-trader/pull/133), commit `08247733`, Render deployment `dep-dcb456c0916s73ebcb80` Live at 2026-12-07 05:23:50 UTC. CI passed (Ruff + 440 tests), Tailwind build and secret-history audit passed. Production `pg_stat_statements` now shows explicit multi-row `VALUES` inserts: one query shape used 58 values per statement (24 calls, 24 inserted rows in the bounded sample); the old single-row query count remained unchanged between two post-deploy samples. This is a small observation window, not an egress percentage. **Stage 2.11 is complete and runtime-validated:** the separate 500,000-entry recent REST-candle LRU suppresses repeated IDs in the rolling one-hour refresh window. On the latest Render instance, multiple 43/43-pair 1-minute refresh cycles completed with zero request failures; recent cycles accepted 43–86 new rows and skipped 2,451–2,494 duplicates. The 5m/15m refresh also completed all 86 requests with zero failures. Render memory stayed around 184.6–187.2 MB during the observed warm-up window and health checks returned 200. The 1m cycle still takes about 77–106 seconds against a configured 60-second cadence, so the cadence was not changed and this remains an operational follow-up. These logs show duplicate suppression, not a measured egress percentage. Keep `TRADING_MODE=paper` and `LIVE_TRADING_ENABLED=false`.


**Stage 2.12 — Direct PostgreSQL candle row selection (complete and deployed):** The PostgreSQL candle-history query now selects complete rows directly through the existing ordered `DISTINCT ON` index scan, avoiding the former per-row primary-key rejoin. A production `EXPLAIN ANALYZE` comparison for `btc_jpy` 1-minute candles at a 1,000-row limit measured 819 ms and 5,491 shared-buffer hits for the prior narrow-selector-plus-rejoin query, versus 2.5 ms and 491 hits for direct row selection. This is a single warm-cache query-plan experiment, not a production-wide latency or egress percentage. Regression assertions were updated. PR [#135](https://github.com/sannypro/sanny-crypto-ai-trader/pull/135) merged as `a2c4a57b`; CI passed (Ruff, pytest, Tailwind build, secret-history audit). Render deployment `dep-dcb4eubbc2fs73f6nlc0` became Live at 2026-12-07 05:44:44 UTC; the new instance passed repeated `/api/v1/health` 200 checks and startup confirmed `trading_mode=paper` and `live_trading_enabled=False`. No schema/index, strategy, risk, ledger, or order-execution changes were made. Paper mode and live-trading-disabled settings remain unchanged.


**Stage 2.13 — PostgreSQL planner statistics (complete, 2026-12-07):** The candle-history query's index scan estimate was severely low before extended statistics (73–301 estimated rows versus 12,000 returned for sampled 1-minute pairs). Added `market_events_pair_interval_stats` on `pair` and the `payload->>'interval'` expression, with MCV/dependencies/ndistinct statistics; raised its statistics target to 500 and re-ran `ANALYZE public.market_events`. This is tracked in migrations `20261207061342_market_events_pair_interval_planner_stats.sql` and `20261207061508_increase_market_events_pair_interval_stats_target.sql`. The MCV list increased from 100 to 150 entries. After tuning, sampled 1-minute DISTINCT estimates were 12,301 (BTC), 11,939 (ETH), 12,177 (XRP), and 9,801 (MASK) against 12,000 actual rows; sampled ETH 15-minute estimate was 1,188 against 1,176 actual rows. BTC 5-minute estimate was 2,973 against 3,530 actual rows. The planner still uses the existing partial candle index; no new index or table columns were added. This improves cardinality estimates, not a proven runtime or egress reduction. Query execution times varied during the tests and are not treated as a benchmark. Paper mode and live trading disabled remain unchanged.

## Egress / database reliability roadmap — latest checkpoint (2026-12-07)

The detailed stage ledger is maintained in [docs/EGRESS_DATABASE_RELIABILITY_ROADMAP.md](docs/EGRESS_DATABASE_RELIABILITY_ROADMAP.md).

**Verified through Stage 2.17 rollback:**
- Stage 2.11 recent REST candle ID cache: deployed and runtime-validated; repeated one-hour duplicates are skipped, with no measured egress percentage.
- Stage 2.12 direct PostgreSQL candle-history row selection: deployed; tested query plans use the existing partial index.
- Stage 2.13 pair + JSON interval extended planner statistics: applied and versioned in `supabase/migrations`; representative planner estimates substantially improved.
- Stage 2.14 shared Bitbank REST priority lanes and request-duration metrics: deployed. The global four-request cap and 300 ms request-start pacing remain unchanged.
- Stage 2.15/2.16 ingestion diagnostics show REST fetches average about 575 ms, while candle ingestion averages about 5.2 seconds. Average write-lock wait is about 3.9 seconds and repository persistence about 1.3 seconds, identifying shared single-writer contention as the main measured delay.
- Stage 2.17 priority write-gate experiment was rolled back after a production instance stopped emitting candle-refresh progress for more than 100 seconds. Rollback PR [#143](https://github.com/sannypro/sanny-crypto-ai-trader/pull/143) is deployed; health returned 200, startup confirmed paper mode, and the restored instance completed 43/43 1m pairs in 129.1 seconds with zero request failures. Do not reintroduce the same condition-based gate without a redesigned FIFO queue and production-like stress tests.

**Stage 2.18 — pair-batched candle ingestion (merged, deployed, runtime-validated):** PR [#144](https://github.com/sannypro/sanny-crypto-ai-trader/pull/144) groups four pairs into one candle-ingestion call. Render deployment `dep-dcb5gkss728c739mt6ig` became Live at 06:56:43 UTC on instance `srv-dc992o7lk1mc73e6o2og-zgqld`. Two complete 1m cycles finished in 61.7s and 40.9s; the overlapping 5m/15m cycle finished in 64.1s. Each phase used 11 ingestion batches for 43 pairs, with zero request or ingest failures. The first 1m cycle (overlapping the slow refresh) reduced average write-lock wait to 1.86s; the 5m/15m phase averaged 1.64s. Render memory rose from about 118 MB during startup to about 144 MB and stayed flat in the observed window. These are early production observations, not a guaranteed latency or egress percentage. Backfill readiness found zero pending pairs, so active-backfill fairness still needs observation.

Stage 2.17's condition-based write gate remains reverted. No quantified Supabase egress reduction is claimed; the Stage 1 Usage attribution limitation remains open. Keep `TRADING_MODE=paper` and `LIVE_TRADING_ENABLED=false`.


## Stage 2.19 — Bitbank stream observability

The public Bitbank Socket.IO worker emits periodic ticker/transaction freshness and queue-health diagnostics (connection, reconnects, queue depth, dropped messages, per-channel pair/event counts, event ages and ingestion failures). This is observability only; stream subscriptions, bounded queue capacity, candle batching, request pacing and paper-trading behavior are unchanged. Production validation remains pending until Render emits multiple health snapshots.


## Stage 2.20 — Bitbank stream startup diagnostics

The stream worker now logs when its background task starts, when each connection attempt begins, and when ticker/transaction subscriptions are prepared. Socket.IO connection setup is bounded by a 15-second outer timeout so a stalled connection attempt returns to the reconnect/error path. This is diagnostic hardening only; subscriptions, queue capacity, REST pacing, candle refresh, and paper-trading behavior are unchanged. Production runtime validation is pending.


## Stage 2.21 — Stream background task lifecycle diagnostics

The FastAPI lifespan now logs whether the Bitbank stream background task was scheduled or disabled by configuration. A task completion callback records cancellation, unexpected exit, and unhandled exceptions with traceback. This helps distinguish task scheduling from coroutine startup and connection failures. No stream subscription, database, candle refresh, or trading behavior was changed. Runtime validation is pending.

## Stage 2.22 — Stream worker log routing diagnostics

Production confirmed the Bitbank stream background task was scheduled, but worker startup/connection logs were absent while the candle refresh and health endpoint remained active. The worker now uses the same configured Uvicorn error logger as the application lifecycle, and a wrapper logs coroutine entry before invoking the worker. This isolates logger-routing issues from task scheduling/execution. No stream, database, candle-refresh, or trading behavior was changed; runtime verification remains pending.


### Bitbank stream reliability — latest stages (2026-12-07)

- **Stage 2.23:** PR [#147](https://github.com/sannypro/sanny-crypto-ai-trader/pull/147) deployed separate bounded ticker/transaction queues, ticker coalescing, and transaction-priority fairness. Production showed no true ticker/transaction drops or ingestion failures; ticker backlog/fairness required further work.
- **Stage 2.24:** PR [#148](https://github.com/sannypro/sanny-crypto-ai-trader/pull/148) tightened the transaction burst limit from 32 to 4. Production ticker event counts increased steadily; queue pressure remained.
- **Stage 2.25:** PR [#149](https://github.com/sannypro/sanny-crypto-ai-trader/pull/149) added per-channel queue depths and processing throughput/latency. Long-running Render snapshots show ticker queue generally 40–43, transaction queue varying and reaching 73 in the observed sample; average event-processing time was about 1.51 s for ticker and 1.68 s for transactions. At 12:34 UTC, the candle refresh completed 43/43 pairs in 42.4 s with 11 batches and zero failures; average lock wait was 680 ms and persistence 1,344 ms. These are bounded observations, not egress or latency guarantees.- **Stage 2.26:** PR [#150](https://github.com/sannypro/sanny-crypto-ai-trader/pull/150) merged as 98959cd7. CI (Ruff, pytest, Tailwind build, secret-history scan) passed. Render deployment dep-dcbafksipgvc73bb59hg became Live; replacement instance srv-dc992o7lk1mc73e6o2og-bpxtp completed startup, connected the Bitbank stream for 43 pairs, and returned repeated health 200s. Its first 60-second health snapshot reported ticker lock wait 3,052 ms average / 9,687 ms max and repository write 1,335 ms average / 1,567 ms max; transaction lock wait 1,879 ms average / 2,515 ms max and repository write 1,206 ms average / 1,258 ms max. A second snapshot at 12:37:50 UTC showed ticker lock wait 1,720 ms average / repository write 1,338 ms, and transaction lock wait 1,030 ms / repository write 1,214 ms; queue depths were ticker 43 and transactions 18, with zero true drops/failures. After the overlapping refresh ended, a 1m cycle completed 43/43 pairs in 42.5 s, with 860 ms average lock wait and 1,223 ms persistence. A third snapshot at 12:38:51 UTC showed ticker lock wait 1,113 ms / repository write 1,293 ms and transaction lock wait 831 ms / repository write 1,230 ms; transaction queue depth fell to 8. All three snapshots reported connected=True, reconnects=0, zero true drops, and zero ingest failures. These are cumulative worker averages over a short observation window, not per-minute latency percentiles; continue longer observation before choosing an optimization.

The growing transaction queue is the next measured concern. Do not change queue bounds, fairness, persistence semantics, or trading logic until Stage 2.26's lock-wait versus repository-write metrics identify the bottleneck. Keep TRADING_MODE=paper and LIVE_TRADING_ENABLED=false.


### Stage 2.27 — per-health-window Bitbank stream database latency

- PR [#152](https://github.com/sannypro/sanny-crypto-ai-trader/pull/152) merged as 7e27d3b9; Ruff, pytest, Tailwind build, and secret-history scan passed.
- Render deployment dep-dcbajfu8bjmc73a79sbg is Live. Replacement instance srv-dc992o7lk1mc73e6o2og-gjdwd completed startup, connected 43 Bitbank pairs, and returned HTTP 200 health checks.
- The first 60-second window (12:45:22 UTC) recorded ticker lock-wait 4 samples / 1,318 ms average / 2,062 ms max and repository-write 4 / 1,412 ms / 2,005 ms. Transactions recorded lock-wait 16 / 1,614 ms / 2,408 ms and repository-write 16 / 1,249 ms / 1,603 ms. Queue depths were ticker 43 and transactions 9; true drops and ingest failures were zero.
- This first window overlapped startup 1m and 5m/15m candle refreshes plus a backfill-readiness scan. Those candle phases took 62.7 s and 65.1 s; lock-wait averages were 1,793 ms and 1,643 ms. The readiness scan took 13.3 s and found zero pairs needing history. The clean follow-up window at 12:46:22 UTC, after the slow refresh/readiness work ended, showed ticker lock wait 7 samples / 349 ms average / 1,243 ms max and repository write 7 / 1,203 ms / 1,216 ms; transaction lock wait 28 / 354 ms / 1,465 ms and repository write 28 / 1,218 ms / 1,620 ms. Queue depths were ticker 43 and transactions 13; true drops/failures remained zero. This points to transient lock contention during overlapping background work, while repository write time remains the larger steady per-event cost. Continue another window before any optimization.



#### Stage 2.27 follow-up production observation (2026-12-07)

Five additional per-health-window snapshots from the Stage 2.27 Render instance confirm that repository-write duration is consistently about 1.17–1.20 seconds per stream event, while lock wait is usually lower and variable. At 12:57:35 UTC, ticker lock wait/write averaged 339/1,192 ms (7 samples) and transaction lock wait/write 205/1,201 ms (29/22 samples); queue depths were 42 ticker and 11 transactions. At 12:58:38 UTC the corresponding values were 200/1,174 ms and 338/1,195 ms, with queues 43/24. At 12:59:38 UTC they were 680/1,174 ms and 232/1,205 ms, with queues 40/21. At 13:00:40 UTC they were 169/1,173 ms and 345/1,204 ms, with queues 43/27. At 13:01:43 UTC they were 515/1,174 ms and 299/1,190 ms, with queues 43/37. All five snapshots reported connected=True, reconnects=0, zero true ticker/transaction drops, and zero ingest failures. Candle refreshes continued to complete 43/43 pairs in about 40 seconds with zero failures.

The queue observation needs attention: transaction queue depth rose from 11 to 37 over the five snapshots, even though processing continued and no drops were recorded. Therefore a healthy connection and zero drops do not prove the consumer is keeping up. Repository-write timing is the dominant measured per-event phase, but current timing still combines connection checkout, SQL execution, returned-ID materialization, and transaction completion. Do not change concurrency or persistence semantics until these subphases and queue arrival/service rates are measured.


#### Stage 2.28 — repository write and stream throughput diagnostics (merged/deployed; runtime observation pending)

PR [#156](https://github.com/sannypro/sanny-crypto-ai-trader/pull/156) merged as `34841c7b1f07a97a59c1aaab6854e6e87b25b1f4`. Ruff and all 452 tests passed; dashboard build and secret-history audit passed. Render deployment `dep-dcbb89k9v7es738p9q60` became Live. Replacement instance `srv-dc992o7lk1mc73e6o2og-z2tsc` completed startup, connected Bitbank for 43 pairs, and returned repeated `/api/v1/health` HTTP 200 responses. Startup logs confirmed `trading_mode=paper` and `live_trading_enabled=False`.

The repository now records per-health-window timings for deduplication, connection/transaction acquisition, model serialization, statement preparation, SQL execution, returned-result materialization, and transaction completion. Both single-event and batched writes are instrumented. The stream worker now reports per-window ticker/transaction event arrivals and processed deltas plus queue start/end depths. These are diagnostics only; persistence semantics, schema, pool, batch size, queue bounds, fairness, and trading behavior were not changed. The first Stage 2.28 health window is pending; do not claim a performance improvement until at least three consecutive windows have been observed.


#### Stage 2.28 production acceptance (2026-12-07)

Three consecutive 60-second production windows were captured on replacement instance `srv-dc992o7lk1mc73e6o2og-tzzrl` after the documentation-only redeploy. Repository subphase averages were stable: connection/transaction acquisition 611 ms, 606 ms, and 598 ms; SQL execution 446 ms, 453 ms, and 462 ms; transaction completion 148 ms, 149 ms, and 152 ms. Serialization, statement preparation, and returned-result materialization were negligible. The acquisition phase still includes both SQLAlchemy connection checkout and transaction begin, so it is not a pure pool-wait measurement.

Per-window stream deltas matched arrivals and processed events in all three windows: ticker 4/4, 7/7, and 6/6; transactions 16/16, 26/26, and 24/24. Transaction queue depths were 5→5, 5→10, and 10→7; ticker queue depths were 43→43, 43→42, and 42→43. All three windows showed connected=True, reconnects=0, zero true drops, and zero ingestion failures. The temporary transaction backlog rose and then fell rather than growing monotonically.

Stage 2.28 runtime acceptance is complete. No performance optimization was applied. The next diagnostic step is to separate SQLAlchemy connection checkout from transaction begin, because their combined acquisition phase is the largest measured cost.


### Stage 2.29 — separate connection checkout and transaction begin (2026-12-07)

- PR [#159](https://github.com/sannypro/sanny-crypto-ai-trader/pull/159) merged and deployed. The repository now times SQLAlchemy connection checkout, transaction begin, SQL execution, transaction completion, and connection release separately for single-event and batch writes. CI passed Ruff, pytest, dashboard build, and secret-history checks; rollback/cleanup behavior is covered by a forced SQL execution failure and successful retry.
- Render deployment `dep-dcbbeb29lscs73bjjoug` became Live. Replacement instance `srv-dc992o7lk1mc73e6o2og-2ltwl` connected Bitbank for 43 pairs, returned health HTTP 200, and remained in paper mode with live trading disabled.
- Three consecutive follow-up production windows at 14:02:39, 14:03:40, and 14:04:44 UTC measured connection checkout averages of 609, 603, and 605 ms; SQL execution 471, 461, and 458 ms; and transaction completion 154, 150, and 153 ms. Transaction begin and connection release rounded to 0 ms (release maximum 0–1 ms). A preceding initial window at 13:42:12 UTC measured checkout 631 ms, SQL execution 464 ms, and transaction completion 158 ms.
- Across the three consecutive windows, ticker arrivals/processed were 10/10, 7/7, and 5/5; transaction arrivals/processed were 39/39, 28/28, and 21/21. Queue depths did not show a sustained rise (transaction queue 39→25→16 in the first two windows; 16→19 in the third health snapshot). All windows reported connected=True, reconnects=0, zero true ticker/transaction drops, and zero ingest failures. Candle refreshes continued to complete all 43 pairs in about 40 seconds with zero request/ingest failures.
- **Conclusion:** connection checkout is the largest measured repository subphase (~0.60 s), followed by SQL execution (~0.46 s) and transaction completion (~0.15 s). The checkout measurement wraps SQLAlchemy `engine.connect().__aenter__()`; it can include pool waiting, pre-ping/connection validation, and connection establishment, so it is not proof of pool saturation. Stage 2.29 runtime acceptance is complete; no pool, concurrency, or persistence settings were changed.

**Next:** Stage 2.30 should add low-risk SQLAlchemy pool lifecycle diagnostics to distinguish checkout delay from connection creation, validation/pre-ping, and pool check-in behavior. Correlate pool events with the existing repository checkout timer. Do not disable pre-ping, resize the pool, or increase write concurrency without evidence. Keep `TRADING_MODE=paper` and `LIVE_TRADING_ENABLED=false`.


### Stage 2.30 — SQLAlchemy pool lifecycle diagnostics (2026-12-07)

- PR [#161](https://github.com/sannypro/sanny-crypto-ai-trader/pull/161) merged and deployed as `dep-dcbbubrbc2fs73fh9af0`. CI passed Ruff, 454 pytest tests, Tailwind build, and secret-history audit.
- Added bounded per-health-window SQLAlchemy pool lifecycle counters for connect, checkout, check-in, invalidate, soft-invalidate, close, reset, and physical connection age at checkout. Listener cleanup is tested and performed on repository close; shared/injected engine ownership remains unchanged.
- Runtime instance `srv-dc992o7lk1mc73e6o2og-ndgkr` completed startup, connected Bitbank for 43 pairs, returned health HTTP 200, and stayed in paper mode with live trading disabled.
- Three consecutive pool windows (14:16:34, 14:17:35, 14:18:35 UTC) recorded 69/66/66 checkouts and matching check-ins; pool connects were 3/0/0; invalidations, soft invalidations, and closes were all zero. Physical connection age at checkout rose as the same pool connections were reused (average 29.9s → 89.7s → 153.2s). A fourth window at 14:19:37 recorded 68 checkouts/check-ins, zero new connects and zero invalidations.
- Repository connection checkout remained ~605–609ms average; SQL execution ~454–468ms; transaction completion ~150–153ms. Pool lifecycle events do not expose pure pool-wait or pre-ping duration, so the ~0.60s checkout remains a composite measurement and is not proof of pool saturation.
- **Additional stream observation:** transaction queue depth moved 0→17→35 across the 14:17:35, 14:18:35, and 14:19:37 windows, despite all 19, 21, and 30 dequeued transaction events being processed in each window. True ticker/transaction drops and ingest failures remained zero. This queue growth is a separate throughput signal and should be investigated before changing concurrency or pool configuration.

Stage 2.31 implementation and acceptance evidence is consolidated below.

### Stage 2.31 — Bitbank producer/consumer backlog diagnostics

- PR [#163](https://github.com/sannypro/sanny-crypto-ai-trader/pull/163) merged as `2cf616478b2a3cc428e58e63506c378dda066709` and deployed as `dep-dcbc42q9lscs73bkp9og`. CI passed Ruff, 455 pytest tests, Tailwind build, and secret-history audit.
- Added per-channel raw message, queue-add, dequeue, coalescing, true-drop, queue high-water, and oldest-pending-age counters. Existing queue capacity, FIFO semantics, ticker coalescing, and fairness were unchanged.
- Six production windows showed transaction raw/dequeued counts and queue depths: 41/16 (25 pending), 20/30 (15), 82/24 (73), 144/62 (155), 86/145 (96), and 58/95 (59). Queue high-water peaked at 158; oldest pending age reached about 66 seconds.
- Ticker queue remained bounded at 43 pairs with 1,630–1,856 coalesces per window and zero true ticker drops. Transaction drops and ingest failures were zero. This established bursty producer/consumer imbalance without changing capacity or concurrency.

### Stage 2.32 — Transaction envelope, queue residence, and ingest-outcome diagnostics

- PR [#166](https://github.com/sannypro/sanny-crypto-ai-trader/pull/166) added queue residence and per-envelope trade-record metrics; PR [#168](https://github.com/sannypro/sanny-crypto-ai-trader/pull/168) added accepted/duplicate/stale/future/out-of-order/empty/invalid outcome counters; PR [#169](https://github.com/sannypro/sanny-crypto-ai-trader/pull/169) preserved fractional records-per-envelope averages. All merged and deployed; no queue or trading behavior changed.
- Three production windows on the Stage 2.32 outcome-instrumented instance:

| UTC | Envelopes | Trade records | Queue wait avg / max | Processing avg | Accepted | Stale |
|---|---:|---:|---:|---:|---:|---:|
| 14:41:41 | 10 | 13 | 11.2 / 34.9 s | 4.58 s | 13 | 0 |
| 14:42:42 | 49 | 82 | 58.1 / 62.6 s | 0.86 s | 40 | 42 |
| 14:43:44 | 50 | 104 | 60.0 / 65.1 s | 0.91 s | 56 | 48 |

- The 60-second trade freshness gate was evaluated at worker processing time. When queue residence approached 60 seconds, 90 records were rejected as stale across the latter two windows, despite being received as stream messages. This isolated a queue-delay/freshness-reference interaction rather than duplicate, future, or out-of-order data.

### Stage 2.33 — Evaluate trade freshness at message receive time

<badge color="success">Merged and runtime-verified</badge>

- PR [#170](https://github.com/sannypro/sanny-crypto-ai-trader/pull/170) merged as `d0261c079889271f6d838e1cb55e716c8d6139c7` and deployed as `dep-dcbcda92p2dc73aoi3lg` (Live). CI passed Ruff, pytest, and secret-history audit.
- Transaction freshness and future-timestamp checks now use the event's original `received_at_ms`, not the later worker processing time. The 60-second maximum trade age and 10-second future tolerance are unchanged. The append-only fallback path uses the same receive-time reference.
- Regression tests prove: a trade fresh when received remains accepted after more than 60 seconds in the internal queue; a trade already stale at receipt is still rejected; a future-dated trade at receipt is still rejected.
- Five post-deploy production windows on instance `srv-dc992o7lk1mc73e6o2og-hrmcp`:

| UTC | Envelopes | Trade records | Queue wait avg / max | Processing avg | Accepted | Stale | Queue end | Oldest pending |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| 14:49:32 | 16 | 29 | 17.2 / 33.6 s | 2.82 s | 29 | 0 | 21 | 38.9 s |
| 14:50:32 | 27 | 40 | 48.4 / 55.8 s | 1.89 s | 40 | 0 | 31 | 44.3 s |
| 14:51:36 | 27 | 44 | 63.3 / 73.4 s | 1.94 s | 44 | 0 | 38 | 73.6 s |
| 14:52:39 | 26 | 37 | 65.8 / 73.6 s | 2.10 s | 37 | 0 | 56 | 70.4 s |
| 14:53:40 | 31 | 76 | 91.1 / 105.9 s | 1.58 s | 76 | 0 | 57 | 103.2 s |

- Across these five windows, 226 trade records were accepted with zero stale, duplicate, future, out-of-order, invalid-envelope, or ingest-failure outcomes. Queue wait exceeded 60 seconds in four windows and exceeded 100 seconds at its maximum in the fifth, yet fresh-at-receipt records were not falsely rejected.
- **Remaining issue:** queue residence and oldest pending age are still rising (queue end 21→57; oldest pending age up to 103 seconds). The fix prevents false stale rejection; it does not increase consumer throughput. True transaction/ticker drops remained zero, and the queue stayed below its configured bound. Paper mode and live-trading-disabled safeguards remained active.

**Next:** Stage 2.34 should prototype a bounded multi-envelope transaction write path to reduce per-envelope database transaction overhead. Preserve FIFO ordering, each envelope's own receive timestamp and quality-gate result, event-ID deduplication, and per-envelope outcome accounting. Benchmark against the current one-envelope write path before any production rollout; do not increase queue capacity or write concurrency without evidence. Keep `TRADING_MODE=paper` and `LIVE_TRADING_ENABLED=false`.


## Stage 2.34 — Bounded multi-envelope transaction batch write (implemented, merged, deployed; production acceptance complete)

PR [#174](https://github.com/sannypro/sanny-crypto-ai-trader/pull/174) merged and deployed as Render deployment `dep-dcbckck9v7es738rokv0`. CI passed Ruff, pytest (466 tests), dashboard build, and secret-history audit. The implementation drains contiguous transaction envelopes in FIFO order up to the existing fairness budget of four, persists the grouped records in one repository batch, and retains each envelope's original receive timestamp. Per-pair monotonic ordering, event-ID deduplication, commit-after-persistence quality state, candle aggregation, bounded queues, and ticker fairness are covered by tests. No pool size, write concurrency, queue capacity, fairness limit, schema, or trading setting changed.

### Production acceptance (2026-12-07)

Replacement instance `srv-dc992o7lk1mc73e6o2og-qvr75` connected Bitbank for 43 pairs, returned health HTTP 200, and remained paper-only (`trading_mode=paper`, `live_trading_enabled=False`). Eight consecutive production windows:

| UTC snapshot | Transaction arrivals / envelopes processed | Batch count / avg envelopes per batch | Trade records accepted | Queue depth | Oldest pending age | Amortized processing per envelope |
|---|---:|---:|---:|---:|---:|---:|
| 15:03:54 | 107 / 28 | 8 / 3.50 | 61 | 79 | 38.5 s | 1.244 s |
| 15:04:55 | 46 / 64 | 16 / 4.00 | 185 | 61 | 75.4 s | 0.474 s |
| 15:05:55 | 53 / 52 | 13 / 4.00 | 96 | 62 | 74.3 s | 0.716 s |
| 15:06:55 | 33 / 52 | 13 / 4.00 | 117 | 43 | 74.8 s | 0.849 s |
| 15:07:56 | 41 / 48 | 12 / 4.00 | 88 | 36 | 46.3 s | 0.899 s |
| 15:08:58 | 49 / 52 | 13 / 4.00 | 100 | 33 | 44.1 s | 0.773 s |
| 15:09:58 | 36 / 56 | 14 / 4.00 | 159 | 13 | 14.3 s | 0.602 s |
| 15:10:59 | 60 / 48 | 12 / 4.00 | 86 | 25 | 23.2 s | 0.882 s |

Across the eight windows, 400 transaction envelopes carrying 892 trade records were processed in 101 repository batches (3.96 envelopes per batch on average), approximately 74.8% fewer transaction repository writes than one write per envelope. Weighted amortized processing time was approximately 765 ms per envelope, versus approximately 2.1 seconds in the pre-batch Stage 2.32 windows. After the initial startup burst, the transaction queue fell from 79 to 13 messages and oldest pending age fell from its ~75-second peak to 14.3 seconds. A later 60-message arrival burst temporarily raised the queue to 25; oldest pending age remained 23.2 seconds.

All 892 trade records were accepted. Duplicate, stale, future-timestamp, out-of-order, empty-envelope, invalid-envelope, and ingest-failure counts were zero. Stream reconnects and true ticker/transaction drops were zero. Ticker oldest-pending age stayed below approximately 5.1 seconds. Candle refresh completed all 43 configured pairs with zero request or ingest failures.

**Conclusion:** Stage 2.34 acceptance is complete. Bounded batching materially reduced repository writes and amortized per-envelope processing cost while preserving ticker fairness and data-quality behavior. The queue and oldest-message age recovered substantially; a short burst caused a bounded rise, without drops or ingest errors. No concurrency or pool tuning was needed.

**Next:** Stage 2.35 should verify steady-state queue recovery over additional windows without changing configuration. Keep the four-envelope cap and current fairness policy. If the queue or oldest age rises across consecutive windows, inspect batch duration and scheduled candle-refresh overlap before proposing another bounded adjustment. Keep `TRADING_MODE=paper` and `LIVE_TRADING_ENABLED=false`.

### Stage 2.35 — steady-state transaction queue recovery (implemented configuration retained; production acceptance complete)

The Stage 2.34 implementation was observed without code or configuration changes on the live Render instance `srv-dc992o7lk1mc73e6o2og-m2czr` (documentation deployment `dep-dcbcpjsipgvc73bf4rng`, Live). Twelve consecutive health windows were captured from 15:14:38 through 15:25:46 UTC on 2026-12-07. Bitbank stayed connected with zero reconnects.

| UTC | Transactions arrived / processed | Queue start → end | Queue high-water | Oldest pending transaction |
|---|---:|---:|---:|---:|
| 15:14:38 | 28 / 28 | 28 → 28 | 28 | 21.2 s |
| 15:15:38 | 60 / 60 | 28 → 3 | 29 | 5.2 s |
| 15:16:39 | 36 / 36 | 3 → 0 | 8 | 0 s |
| 15:17:39 | 36 / 36 | 0 → 6 | 7 | 5.3 s |
| 15:18:40 | 43 / 43 | 6 → 0 | 6 | 0 s |
| 15:19:41 | 31 / 31 | 0 → 0 | 7 | 0 s |
| 15:20:41 | 25 / 25 | 0 → 0 | 4 | 0 s |
| 15:21:42 | 22 / 22 | 0 → 14 | 14 | 8.3 s |
| 15:22:43 | 43 / 43 | 14 → 1 | 17 | 2.1 s |
| 15:23:45 | 26 / 26 | 1 → 5 | 5 | 7.7 s |
| 15:24:46 | 23 / 23 | 5 → 1 | 5 | 0.6 s |
| 15:25:46 | 23 / 23 | 1 → 4 | 4 | 1.7 s |

Across all 12 windows, every transaction arrival was processed in the same window (396/396). The queue briefly peaked at 29, was drained to zero, and finished at four pending messages; there was no sustained upward trend. Oldest pending transaction age peaked at 21.2 seconds in the first observed window and stayed below 8.3 seconds in the remaining windows. True transaction drops, true ticker drops, ingest failures, and reconnects were all zero. Ticker queue high-water remained at its 43-pair bound with coalescing and no true drops; its oldest pending age had one 40.7-second observation and one 16.6-second observation, then returned below 7.6 seconds in subsequent windows.

**Conclusion:** Stage 2.35 steady-state queue recovery acceptance passes for the observed interval. The bounded four-envelope batch and current fairness policy are retained; no queue, concurrency, pool, or persistence tuning is justified by these measurements. This is a finite production observation, not a guarantee against all future traffic patterns.

## Stage 2.36 — candle-refresh overlap and stream recovery observation (runtime-verified; 2026-12-07)

The same 12-window observation included both the regular 1-minute refresh and the 5-minute/15-minute refresh cadence, so the stream queue and batch timings could be compared during scheduled database writes.

- The 1-minute refresh continued to process all 43 pairs. Typical runs completed in 40.5–50.3 seconds; one early overlap window took 62.2 seconds. Every recorded request/ingest failure count was zero.
- The 5-minute/15-minute refresh completed 86 requests across 43 pairs in 59.7–64.6 seconds in the two observed runs, with zero request or ingest failures.
- During the later refresh overlap at 15:24:24–15:25:15, the transaction queue moved 5→1 and then 1→4; oldest pending age was 0.6–1.7 seconds. All 23 transaction envelopes were processed in each adjacent stream window.
- The early refresh overlap at 15:14:34–15:14:37 coincided with a 28-message transaction queue and 21.2-second oldest age. The next window processed 60 envelopes and reduced the queue from 28 to 3; the following window reduced it to zero. This was a recoverable burst, not persistent backlog.
- Transaction batch average duration across the windows varied with load (about 1.9–4.9 seconds per batch); no batch or ingest failures were recorded. During the later 1-minute and 5-minute/15-minute refreshes, average persistence was about 1.22–1.24 seconds and average market-write lock wait about 0.68–1.07 seconds.
- Health logs showed connected=True and reconnects=0 throughout. Paper mode remained active and live trading remained disabled.

**Conclusion:** The longer observation spanning both refresh cadences passed. Scheduled candle refreshes can briefly increase write-lock wait, but the transaction queue recovered and did not exhibit sustained growth; no true drops or ingest failures occurred. Do not change the batch cap, fairness, refresh cadence, pool settings, or write concurrency on this evidence alone.

**Next:** Stage 2.37 should establish a bounded read-path baseline for the database-backed dashboard, candle-history, and readiness queries: per-method sample count, duration average/max, returned-row count where bounded, and timeout/error counts. Drain metrics per health window, avoid SQL text or user data in logs, and do not alter query semantics or add redundant queries. This will distinguish read-side cost from the already-instrumented write path before any egress or index optimization. Keep `TRADING_MODE=paper` and `LIVE_TRADING_ENABLED=false`.


## Stage 2.37 — bounded database read-path diagnostics (implemented, merged, deployed; initial production baseline captured)

PR [#177](https://github.com/sannypro/sanny-crypto-ai-trader/pull/177) merged as `d3437fb08b6e5b8931a30899affac34f57d43eca` and deployed as Render deployment `dep-dcbd2grbc2fs73fjcsk0` (Live). CI passed Ruff, pytest (468 tests), dashboard Tailwind build, and secret-history audit.

The repository now records per-health-window sample count, average/max duration, returned-row totals, error counts, and timeout counts for the bounded read methods: `count_candle_events_by_utc_day`, `count_candle_events_for_range`, `get_candle_readiness_summary`, `list_events`, `list_candle_events`, and `get_persisted_candle_timestamps`. Metrics are drained with the existing processor health window and emitted as `Bitbank database read window`. No SQL text, parameters, credentials, or user data are logged. Query semantics, limits, statement timeouts, indexes, schema, pool settings, and trading behavior are unchanged.

### Deployment and production observations (2026-12-07)

Replacement instance `srv-dc992o7lk1mc73e6o2og-b7d97` completed startup, connected Bitbank for 43 pairs, returned health HTTP 200, and remained paper-only (`trading_mode=paper`, `live_trading_enabled=False`). Three consecutive read-metric windows:

| UTC | Readiness summary samples / avg / max | Readiness rows | Candle-history samples / avg / max | Candle-history rows | Read errors / timeouts |
|---|---:|---:|---:|---:|---:|
| 15:33:53 | 4 / 2,913 / 3,078 ms | 12 | 4 / 1,429 / 1,530 ms | 6,400 | 0 / 0 |
| 15:34:54 | 0 | 0 | 4 / 1,385 / 1,454 ms | 6,400 | 0 / 0 |
| 15:35:56 | 4 / 4,562 / 5,317 ms | 12 | 4 / 1,926 / 3,204 ms | 6,400 | 0 / 0 |

Other read methods had zero samples in these windows; their error and timeout counters also remained zero. The readiness query runs in the historical backfill scan, while candle-history reads were exercised by refresh/backfill consumers. The measured method duration includes connection checkout, statement execution, and row retrieval; it does not yet identify which subphase dominates. The readiness query average increased from 2.91 s to 4.56 s in the window that overlapped a backfill cycle and candle refresh. This is a correlation to investigate, not proof of a single cause.

The 15:35:56 stream window remained connected with zero reconnects, true ticker/transaction drops, and ingest failures. Transaction arrivals/processed were 52/52, but the queue moved from 5 to 32 pending messages and oldest pending age reached 21.0 seconds during a burst. This is bounded but warrants continued observation; do not infer that the queue recovered from this one window.

**Conclusion:** Stage 2.37's instrumentation and three-window read-path baseline are accepted. The first evidence points to readiness-summary reads (roughly 2.9–5.3 s) and 6,400-row candle-history reads (roughly 1.4–3.2 s) as the main measured read paths. There were no read errors or timeouts. No query, pool, concurrency, or write-policy changes were made.

**Next:** Stage 2.38 should split read duration into connection checkout, statement execution, and result materialization for the same bounded methods, preserving the current total-duration metric for comparison. This will determine whether slow readiness/candle-history reads are dominated by pool checkout or actual database work. In parallel, capture the next stream window to verify whether the 32-message transaction backlog drains. Do not change query semantics, pool settings, batch size, or concurrency until both the read subphase and queue-recovery evidence are available. Keep `TRADING_MODE=paper` and `LIVE_TRADING_ENABLED=false`.


## Stage 2.38 — read-query subphase timing and graceful stream shutdown drain (implemented, merged, deployed; production acceptance complete)

PR [#179](https://github.com/sannypro/sanny-crypto-ai-trader/pull/179) merged as `db0eb9c332f5efe5fafb9c795d92245a83e27f36`. CI passed Ruff, pytest (469 tests), Tailwind dashboard build, and secret-history audit. Render deployment `dep-dcbd9hbbc2fs73fjrc00` became Live.

Read-path total duration, rows, errors, and timeouts are retained. Each read method now additionally records connection acquire/release, statement-timeout setup, SQL execution, and result-materialization durations in the same bounded health window. The new measurements cover the same six methods as Stage 2.37. No SQL text, parameters, credentials, connection identifiers, or user data are logged.

The worker shutdown path was also hardened: on cancellation it finishes any already-dequeued batch, disconnects the stream producer, then drains queued events for up to 25 seconds before exiting. It logs drained and remaining counts when a queue is present. This is bounded and does not change normal runtime batching/fairness. A deterministic test verifies that a queued transaction batch is persisted before cancellation completes. On this rollout, the old instance's last queue snapshot was five messages and shutdown followed about 17 seconds later; no explicit drain-start log was emitted, so the final queue depth at cancellation is not independently known.

### Production read-phase acceptance (2026-12-07)

Replacement instance `srv-dc992o7lk1mc73e6o2og-6w44s` completed startup, connected Bitbank for 43 pairs, returned health HTTP 200, and remained paper-only (`trading_mode=paper`, `live_trading_enabled=False`). Four consecutive read windows:

| UTC | Readiness total avg | Checkout | Timeout setup | SQL execute | Materialize | Release |
|---|---:|---:|---:|---:|---:|---:|
| 15:48:42 | 3,164 ms | 614 ms | 468 ms | 1,927 ms | 0 ms | 153 ms |
| 15:49:43 | no readiness sample | — | — | — | — | — |
| 15:50:44 | 3,687 ms | 612 ms | 460 ms | 2,461 ms | 0 ms | 153 ms |
| 15:51:45 | no readiness sample | — | — | — | — | — |

Candle-history reads were sampled four times in every window:

| UTC | Total avg | Checkout | SQL execute | Materialize | Release | Rows |
|---|---:|---:|---:|---:|---:|---:|
| 15:48:42 | 1,530 ms | 611 ms | 745 ms | 9 ms | 153 ms | 6,400 |
| 15:49:43 | 1,448 ms | 600 ms | 579 ms | 3 ms | 150 ms | 6,400 |
| 15:50:44 | 1,485 ms | 612 ms | 705 ms | 2 ms | 153 ms | 6,400 |
| 15:51:45 | 1,529 ms | 608 ms | 621 ms | 3 ms | 151 ms | 6,400 |

All read error and timeout counters were zero. The readiness query's SQL execution (1.93–2.46 s) is the largest component; its separate statement-timeout setup round trip averaged 460–468 ms. Candle-history SQL execution averaged 579–745 ms; row materialization was negligible. Connection checkout stayed around 600–614 ms and release around 150 ms.

The stream recovered from the earlier Stage 2.37 backlog. Across the four windows, transaction queue depth moved 6→6, 6→1, 1→2, and 2→1; oldest pending transaction age was 12.4 s, 0.3 s, 0.3 s, and 1.9 s. Arrivals and processed envelopes matched in every window. Reconnects, true ticker/transaction drops, and ingest failures remained zero.

### Read-only Supabase query-plan audit

The connected Supabase project `zseotgdiktzgidbuncjt` reports approximately 921,066 estimated rows in `public.market_events`: 311 MB heap, 363 MB indexes, and 674 MB total relation size. The existing partial functional index `ix_market_events_pair_interval_closed_ts_v2` is 143 MB and has 12,480 recorded scans (24.6 million index tuples read). A read-only `EXPLAIN (FORMAT JSON)` of the readiness query selected this index for the pair/interval/time-range scan; no sequential scan or missing-index evidence was observed.

A cumulative `pg_stat_statements` snapshot for the readiness query showed 557 calls, mean execution 1,989.5 ms, max 5,192.1 ms, 323,123 shared blocks read, and zero temp blocks written. This corroborates the runtime SQL-execution timings; it is a cumulative snapshot, not a per-window measurement. No DDL, index creation, query rewrite, or database setting was applied.

**Conclusion:** Stage 2.38 read-subphase instrumentation and four-window production acceptance pass. The main measured readiness cost is SQL execution plus a separate timeout-setup round trip; candle-history reads are faster and result materialization is negligible. Existing index selection is already appropriate. The transaction backlog recovered to a small stable queue with no drops or failures.

**Next:** Stage 2.39 should prototype a semantics-preserving readiness-query optimization off the production path. Focus on reducing repeated JSON parsing and/or the extra timeout-setup round trip only if the current 15-second timeout guarantee can be retained. First prove payload timestamp consistency and exact result equivalence against representative persisted data; benchmark the candidate with bounded test data and compare query plans. Do not add another index, change production SQL, weaken statement timeouts, or change pool/concurrency settings without evidence. Keep `TRADING_MODE=paper` and `LIVE_TRADING_ENABLED=false`.

