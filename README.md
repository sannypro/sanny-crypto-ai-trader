# Sanny Crypto AI Trader

A modular, safety-first cryptocurrency trading research and paper-trading platform. Initial exchange target: Bitbank. Initial market: spot. Default execution mode: paper.

## Safety status

**Live trading is disabled by default.** The project currently implements unauthenticated public market-data access only. It cannot submit orders, access account balances, or cancel orders.

## Phase 2 market data

The Bitbank public integration supports ticker data, JPY/all-pair ticker catalogues, order-book snapshots, recent transactions, historical candlesticks, and Socket.IO ticker/transaction streams.

API routes are available under /api/v1/market/bitbank. See the Bitbank Public Market Data guide in docs/BITBANK_PUBLIC_MARKET_DATA.md and the Architecture guide in docs/ARCHITECTURE.md.

## Quick start

    python -m venv .venv
    source .venv/bin/activate
    python -m pip install -e '.[dev]'
    cp .env.example .env
    uvicorn sanny_crypto.main:app --reload

Open http://127.0.0.1:8000/docs or http://127.0.0.1:8000/api/v1/health.

## Tests

    ruff check .
    pytest

Tests use mocked HTTP and Socket.IO transports; they do not place orders or rely on live trading credentials.

## Configuration

Copy .env.example to .env. Defaults are safe: TRADING_MODE=paper and LIVE_TRADING_ENABLED=false. Never commit API keys or the .env file. Phase 2 uses public endpoints without credentials.

## Roadmap

Phase 1: project foundation and CI. Phase 2: Bitbank public market data. Future phases add normalization/storage, quantitative research, strategies, risk controls, paper execution, and only then carefully gated live execution.
