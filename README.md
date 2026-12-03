# Sanny Crypto AI Trader

A modular, safety-first cryptocurrency trading research and paper-trading platform. Initial exchange target: Bitbank. Initial market: spot. Default execution mode: paper.

## Safety status

**Live trading is disabled by default.** The platform currently implements public market-data access, deterministic analysis, news triage and market-quality scanning. It cannot submit orders, access account balances, or cancel orders.

## Market data and analysis

Bitbank REST routes are available under /api/v1/market/bitbank. Normalized event history and health are available under /api/v1/market-data.

Phase 3 normalizes exchange events, rejects duplicate/stale/out-of-order data, aggregates trade-driven 1m/5m/15m candles and stores append-only events.

Phase 4 provides deterministic technical indicators at /api/v1/analysis/indicators/{pair}: SMA, EMA, RSI, MACD, Bollinger Bands, ATR, VWAP and support/resistance.

Phase 5 provides read-only market intelligence at /api/v1/intelligence/market/{pair}. Optional Gemini explanation is at /api/v1/intelligence/interpret/{pair}; AI explanations are not trading instructions.

## Phase 6 — Research-first short-term spot system

Phase 6.1 documents volatility, macro/news shocks, liquidity gaps, liquidation-risk proxies and cross-asset contagion.

Phase 6.2 adds RSS news ingestion at /api/v1/news/ingest and retrieval at /api/v1/news/articles. It stores source provenance, timestamps, canonical URLs, duplicate groups, event categories, heuristic impact/sentiment labels and matched assets. News is unverified evidence, not a signal.

Phase 6.3 adds a dynamic Bitbank JPY spot-pair scanner at /api/v1/scanner/bitbank/jpy. It joins Bitbank's public pair metadata and status endpoints with the all-JPY ticker feed, removes disabled/suspended/non-NORMAL markets, checks ticker freshness, estimated 24h JPY turnover and best-bid/ask spread, then ranks eligible pairs by observable data quality. It does not rank expected returns or trade opportunities. Thresholds are initial configurable safety filters, not proven profitable cutoffs.

## API examples

    POST /api/v1/news/ingest
    GET  /api/v1/news/articles?limit=50
    GET  /api/v1/scanner/bitbank/jpy?limit=50

## Quick start

    python -m venv .venv
    source .venv/bin/activate
    python -m pip install -e '.[dev]'
    cp .env.example .env
    uvicorn sanny_crypto.main:app --reload

## Configuration

Keep TRADING_MODE=paper and LIVE_TRADING_ENABLED=false. News feeds and scanner filters can be configured in .env. Never commit .env or real API keys. GEMINI_API_KEY is optional for the separate market explanation endpoint.

## Tests

    ruff check .
    pytest

Tests use mock HTTP transports and local SQLite. They do not prove external Bitbank uptime, a live feed session, Gemini availability, or trading profitability.
