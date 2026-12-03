# Sanny Crypto AI Trader

A modular, safety-first cryptocurrency trading research and paper-trading platform. Initial exchange target: Bitbank. Initial market: spot. Default execution mode: paper.

## Safety status

Live trading is disabled by default. The platform implements public market-data access, deterministic analysis, news triage, market-quality scanning, order-book estimates, strategy research, paper risk checks and historical execution replay. It cannot submit orders, access account balances, or cancel orders.

## Phase 6 — Research-first short-term spot system

Phase 6.1 documents volatility, macro/news shocks, liquidity gaps, liquidation-risk proxies and cross-asset contagion.

Phase 6.2 adds RSS news ingestion and retrieval with provenance, timestamps, duplicate groups and heuristic event/impact/asset labels.

Phase 6.3 adds dynamic Bitbank JPY spot-pair discovery and market-quality ranking.

Phase 6.4 measures order-book spread, depth, imbalance, snapshot age, ticker/book divergence and hypothetical execution slippage.

Phase 6.5 evaluates long-only spot research hypotheses from closed 1m/5m/15m candles with pair-specific fees, cost hurdles and a news risk guard.

Phase 6.6 adds a paper-only portfolio risk evaluator. POST /api/v1/risk/evaluate accepts an explicit portfolio snapshot and research-approved entry/stop reference and calculates capped size, stop risk, exposure, cash reserve, daily loss, trade-count, loss-streak and cooldown gates. It does not connect to account balances or submit orders.

Phase 6.7 adds a conservative 1-minute historical execution replay at POST /api/v1/backtest/simulate. Signals are explicit inputs and must align to a closed-candle timestamp/reference close. Every entry is filled no earlier than the next bar open. It includes fees, spread, slippage, cash reserve, position caps, gap/no-fill checks, adverse-first same-bar stop/target handling, end-of-history liquidation and four stress scenarios. It simulates execution; it does not independently prove that the upstream signal generator is unbiased or profitable.

## API examples

    POST /api/v1/news/ingest
    GET  /api/v1/news/articles?limit=50
    GET  /api/v1/scanner/bitbank/jpy?limit=50
    GET  /api/v1/microstructure/bitbank/jpy?notional_jpy=10000&limit=10
    GET  /api/v1/strategy/research/btc_jpy?limit=200
    POST /api/v1/risk/evaluate
    POST /api/v1/backtest/simulate

## Quick start

    python -m venv .venv
    source .venv/bin/activate
    python -m pip install -e '.[dev]'
    cp .env.example .env
    uvicorn sanny_crypto.main:app --reload

## Configuration

Keep TRADING_MODE=paper and LIVE_TRADING_ENABLED=false. News feeds, scanner filters, microstructure gates, strategy cost assumptions and risk limits can be configured in .env. Never commit .env or real API keys. GEMINI_API_KEY is optional for the separate market explanation endpoint.

## Tests

    ruff check .
    pytest

Tests use mock HTTP transports and local SQLite. They do not prove external Bitbank uptime, a live news feed session, Gemini availability, or trading profitability.
