# Sanny Crypto AI Trader

A modular, safety-first cryptocurrency trading research and paper-trading platform. Initial exchange target: Bitbank. Initial market: spot. Default execution mode: paper.

## Safety status

**Live trading is disabled by default.** The current project implements public market-data access and deterministic analysis only. It cannot submit orders, access account balances, or cancel orders.

## Market data and analysis

Bitbank REST routes are available under /api/v1/market/bitbank. Normalized event history and health are available under /api/v1/market-data.

The Phase 3 pipeline normalizes exchange events, rejects duplicate/stale/out-of-order data, aggregates trade-driven 1-minute/5-minute/15-minute candles, and stores append-only events.

Phase 4 provides deterministic technical indicators and support/resistance at /api/v1/analysis/indicators/{pair}: SMA, EMA, RSI, MACD, Bollinger Bands, ATR, rolling VWAP, and descriptive context.

Phase 5 provides read-only market intelligence at /api/v1/intelligence/market/{pair}: ADX/+DI/-DI trend classification, ATR-relative volatility regime, normalized momentum score, prior-volume anomaly detection, and candle-close/volume/ADX breakout confirmation. Its condition score is heuristic, not a probability or expected return.

Optional Gemini interpretation is available at /api/v1/intelligence/interpret/{pair}. It explains supplied metrics using structured output and requires GEMINI_API_KEY. It does not create strategy signals or orders.

## Phase 6 — Research-first short-term spot system

Phase 6 begins with a research specification for volatility, macro/news shocks, liquidation-risk proxies, liquidity gaps, cross-asset contagion and sentiment spillovers. See docs/PHASE_6_1_VOLATILITY_RESEARCH.md and docs/PHASE_6_SCALPING_RESEARCH_PLAN.md.

The intended system scans all supported Bitbank JPY spot pairs, ranks opportunities only after market-wide and asset-specific risk checks, and may choose no trade. All strategies must include fees, spread, slippage, market impact and uncertainty. There is no promise of zero loss. Derivatives liquidation, funding, open interest and on-chain whale metrics are unavailable unless separately sourced and validated.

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

Tests use mocked exchange transports and local SQLite. They do not prove continuous production connectivity, Gemini availability, or trading profitability.

## Configuration and secrets

Copy .env.example to .env. Keep TRADING_MODE=paper and LIVE_TRADING_ENABLED=false. For optional AI explanations, set GEMINI_API_KEY and optionally GEMINI_MODEL=gemini-3.8-flash. Never commit real API keys or the .env file.

## Roadmap

Phase 1: foundation and CI. Phase 2: Bitbank public API. Phase 3: normalized market-data pipeline and persistence. Phase 4: technical indicators. Phase 5: deterministic market intelligence and optional Gemini explanation. Phase 6: research-first short-term spot trading, risk gates, cost-aware validation and paper testing. Later phases add broader quant research and only then separately gated live execution.
