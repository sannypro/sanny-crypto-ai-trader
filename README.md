# Sanny Crypto AI Trader

A modular, safety-first cryptocurrency trading research and paper-trading platform. Initial exchange target: Bitbank. Initial market: spot. Default execution mode: paper.

## Safety status

Live trading is disabled by default. The platform implements public market-data access, deterministic analysis, news triage, market-quality scanning, order-book estimates, strategy research and pre-trade risk sizing. It cannot submit orders, access account balances, or cancel orders.

## Phase 6 — Research-first short-term spot system

Phase 6.1 documents volatility, macro/news shocks, liquidity gaps, liquidation-risk proxies and cross-asset contagion.

Phase 6.2 adds RSS news ingestion and retrieval. It stores provenance, timestamps, canonical URLs, duplicate groups and heuristic event/impact/asset labels.

Phase 6.3 adds dynamic Bitbank JPY spot-pair discovery and market-quality ranking.

Phase 6.4 measures order-book spread, depth, imbalance, snapshot age, ticker/book divergence and hypothetical execution slippage.

Phase 6.5 evaluates two long-only spot research hypotheses from closed 1m/5m/15m candles: trend pullback and volume/ADX-confirmed breakout. It applies transaction-cost hurdles and news freshness/high-impact gates.

Phase 6.6 adds pre-trade portfolio risk evaluation: position sizing from stop distance and all-in cost buffers, per-entry risk budget, daily loss lock, per-position and total exposure caps, max positions/trades, consecutive-loss limit, cooldown, Bitbank pair status checks and operator-configured emergency kill switch. It never places an order and consumes a paper-ledger snapshot supplied in the request; this request data must become authoritative from the paper ledger before use in automated processes.

## API examples

    POST /api/v1/news/ingest
    GET  /api/v1/news/articles?limit=50
    GET  /api/v1/scanner/bitbank/jpy?limit=50
    GET  /api/v1/microstructure/bitbank/jpy?notional_jpy=10000&limit=10
    GET  /api/v1/strategy/research/btc_jpy?limit=200
    GET  /api/v1/risk/controls
    POST /api/v1/risk/evaluate

## Quick start

    python -m venv .venv
    source .venv/bin/activate
    python -m pip install -e '.[dev]'
    cp .env.example .env
    uvicorn sanny_crypto.main:app --reload

## Configuration

Keep TRADING_MODE=paper and LIVE_TRADING_ENABLED=false. The operator kill switch blocks all risk approvals when RISK_KILL_SWITCH_ENABLED=true. Never commit .env or real API keys. Other news, scanner, microstructure, strategy and risk thresholds can be configured in .env. GEMINI_API_KEY is optional for the separate market explanation endpoint.

## Tests

    ruff check .
    pytest

Tests use mock HTTP transports and local SQLite. They do not prove external Bitbank uptime, a live feed session, Gemini availability, or trading profitability.
