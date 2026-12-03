# Sanny Crypto AI Trader

A modular, safety-first cryptocurrency trading research and paper-trading platform. Initial exchange target: Bitbank. Initial market: spot. Default execution mode: paper.

## Safety status

Live trading is disabled by default. The platform implements public market-data access, deterministic analysis, news triage, market-quality scanning and order-book execution-cost estimates. It cannot submit orders, access account balances, or cancel orders.

## Phase 6 — Research-first short-term spot system

Phase 6.1 documents volatility, macro/news shocks, liquidity gaps, liquidation-risk proxies and cross-asset contagion.

Phase 6.2 adds RSS news ingestion at /api/v1/news/ingest and retrieval at /api/v1/news/articles. It stores source provenance, timestamps, canonical URLs, duplicate groups, event categories, heuristic impact/sentiment labels and matched assets. News is unverified evidence, not a signal.

Phase 6.3 adds dynamic Bitbank JPY spot-pair discovery and market-quality ranking at /api/v1/scanner/bitbank/jpy. It excludes disabled, suspended, stale, wide-spread or low-turnover markets. The score measures data quality, not expected returns.

Phase 6.4 adds order-book depth and microstructure measurements at /api/v1/microstructure/bitbank/jpy. It measures spread, depth within 10/25/50 bps, book imbalance, snapshot age, ticker/book divergence and hypothetical buy/sell slippage for a requested JPY notional. It uses a bounded shortlist and concurrent depth reads. Snapshot-derived fills are estimates only; no orders are placed.

## API examples

    POST /api/v1/news/ingest
    GET  /api/v1/news/articles?limit=50
    GET  /api/v1/scanner/bitbank/jpy?limit=50
    GET  /api/v1/microstructure/bitbank/jpy?notional_jpy=10000&limit=10

## Quick start

    python -m venv .venv
    source .venv/bin/activate
    python -m pip install -e '.[dev]'
    cp .env.example .env
    uvicorn sanny_crypto.main:app --reload

## Configuration

Keep TRADING_MODE=paper and LIVE_TRADING_ENABLED=false. News feeds, scanner filters and microstructure gates can be configured in .env. Never commit .env or real API keys. GEMINI_API_KEY is optional for the separate market explanation endpoint.

## Tests

    ruff check .
    pytest

Tests use mock HTTP transports and local SQLite. They do not prove external Bitbank uptime, a live feed session, Gemini availability, or trading profitability.
