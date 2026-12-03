# Sanny Crypto AI Trader

A modular, safety-first cryptocurrency trading research and paper-trading platform. Initial exchange target: Bitbank. Initial market: spot. Default execution mode: paper.

## Safety status

**Live trading is disabled by default.** The current project implements public market-data access and deterministic analysis only. It cannot submit orders, access account balances, or cancel orders.

## Market data and analysis

Bitbank REST routes are available under /api/v1/market/bitbank. Normalized event history and health are available under /api/v1/market-data.

The Phase 3 pipeline normalizes exchange events, rejects duplicate/stale/out-of-order data, aggregates trade-driven 1-minute/5-minute/15-minute candles, and stores append-only events.

Phase 4 provides deterministic technical indicators and support/resistance at /api/v1/analysis/indicators/{pair}: SMA, EMA, RSI, MACD, Bollinger Bands, ATR, rolling VWAP, and descriptive context.

Phase 5 provides read-only market intelligence at /api/v1/intelligence/market/{pair}: ADX/+DI/-DI trend classification, ATR-relative volatility regime, normalized momentum score, prior-volume anomaly detection, and candle-close/volume/ADX breakout confirmation. Its condition score is heuristic, not a probability or expected return. Optional Gemini interpretation is at /api/v1/intelligence/interpret/{pair}; AI explanations are not trading instructions.

## Phase 6 — Research-first short-term spot system

Phase 6.1 documented volatility, macro/news shocks, liquidity gaps, liquidation-risk proxies, cross-asset contagion and sentiment spillovers. See docs/PHASE_6_1_VOLATILITY_RESEARCH.md and docs/PHASE_6_SCALPING_RESEARCH_PLAN.md.

Phase 6.2 adds RSS news intake at /api/v1/news/ingest and stored news retrieval at /api/v1/news/articles. It records source provenance, article/fetch timestamps, canonical URLs, duplicate identifiers, deterministic event categories, impact triage, sentiment, matched asset symbols and freshness. These are heuristic labels, not verified facts, price forecasts or trade instructions. Configure feeds through NEWS_FEEDS. Publisher terms apply; enable only feeds permitted for your use. News is fetched only when the ingest endpoint is called; no background polling is enabled by default.

The initial configured feeds are Cointelegraph, CoinDesk and The Block. Feed availability and policies can change; errors are reported per source. Bitbank's official API documentation points to its service-announcement blog tag, but this phase does not assume it is an RSS feed.

## API examples

    POST /api/v1/news/ingest
    GET  /api/v1/news/articles?limit=50
    GET  /api/v1/news/articles?asset=BTC&impact=high

## Quick start

    python -m venv .venv
    source .venv/bin/activate
    python -m pip install -e '.[dev]'
    cp .env.example .env
    uvicorn sanny_crypto.main:app --reload

Open http://127.0.0.1:8000/docs or http://127.0.0.1:8000/api/v1/health.

## Storage and optional stream

Local development defaults to SQLite at ./sanny_crypto_market.db. Hosted deployments can set DATABASE_URL to a PostgreSQL async URL, for example postgresql+asyncpg://user:password@host:5432/database.

The Bitbank Socket.IO consumer is disabled by default. Set MARKET_DATA_STREAM_ENABLED=true and configure MARKET_DATA_PAIRS to opt in to public ticker and transaction streaming. The consumer does not submit orders.

## Tests

    ruff check .
    pytest

Tests use mocked exchange/news transports and local SQLite. They do not prove continuous production connectivity, Gemini availability, or trading profitability.

## Configuration and secrets

Copy .env.example to .env. Keep TRADING_MODE=paper and LIVE_TRADING_ENABLED=false. For optional AI explanations, set GEMINI_API_KEY and optionally GEMINI_MODEL=gemini-3.8-flash. Never commit real API keys or the .env file.

## Roadmap

Phase 1: foundation and CI. Phase 2: Bitbank public API. Phase 3: normalized market-data pipeline and persistence. Phase 4: technical indicators. Phase 5: deterministic market intelligence and optional Gemini explanation. Phase 6.1: volatility and risk research. Phase 6.2: news intelligence. Remaining Phase 6 stages: all-pair scanning, market microstructure, short-term strategy research, risk controls, cost-aware backtesting, walk-forward selection and paper validation. Live execution remains out of scope.
