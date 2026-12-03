# Sanny Crypto AI Trader — Architecture

## Principles
- Paper trading is the default; live execution remains disabled.
- Strategy research, risk validation, and exchange execution are separate boundaries.
- Exchange adapters are isolated from strategy implementations.
- Every future order intent must pass through a risk gate before any execution adapter.
- Timestamps are Unix milliseconds in event storage; display timezone defaults to Asia/Tokyo.
- Secrets are environment-injected and never committed.

## Current data and analysis flow

    Bitbank REST / Socket.IO
              |
              v
       Bitbank DTO models
              |
              v
      Canonical event normalizer
              |
              v
       Data quality gate
       dedupe / freshness /
       timestamp / sequence
              |
              v
       MarketDataProcessor
          /          \
         v            v
    Candle builder   SQL event log
         |            |
         +------> Technical Analysis API
                        |
            SMA / EMA / RSI / MACD
            Bollinger / ATR / VWAP
            Support / Resistance

## Target trading flow

    Normalized Market Data
              |
              v
       Feature / Indicator Engine
              |
              v
       AI Research and Market Regime
              |
              v
        Strategy Orchestrator
       /        |          \
    Scalping  Intraday     Swing
       \        |          /
            Risk Gate
                |
      Paper / Live Execution Adapter
                |
        Portfolio and Ledger
                |
          FastAPI Backend
                |
       React Web Dashboard

## Repository layout

- src/sanny_crypto/api/: HTTP routes and schemas
- src/sanny_crypto/analysis/: deterministic indicators and price-level analysis
- src/sanny_crypto/core/: shared enums, errors, clocks
- src/sanny_crypto/config.py: validated application settings
- src/sanny_crypto/exchange/bitbank/: Bitbank public REST and Socket.IO adapters
- src/sanny_crypto/market_data/: canonical events, quality checks, aggregation, and persistence
- src/sanny_crypto/strategies/: future strategy implementations
- src/sanny_crypto/risk/: future order and portfolio risk controls
- src/sanny_crypto/execution/: future paper/live adapters
- src/sanny_crypto/research/: future backtesting and validation
- tests/: unit and integration tests
- docs/: architecture and operations guides

## Phase completion

- Phase 1: Python foundation, safe config defaults, FastAPI health endpoint, GitHub Actions CI.
- Phase 2: Bitbank public REST and Socket.IO ticker/transaction adapter.
- Phase 3: normalized market event ingestion, data-quality gates, trade-driven OHLCV aggregation, SQL event persistence, and market-data read APIs.
- Phase 4: Decimal-based SMA, EMA, RSI, MACD, Bollinger Bands, ATR, rolling VWAP, pivot support/resistance, and read-only analysis API.

## Explicitly not implemented

No order submission/cancellation, account balances, API-key signing, trading strategy, prediction model, or live-trading execution exists in the current codebase. Indicator and support/resistance outputs are descriptive analysis, not trading instructions. Depth-diff order-book reconstruction is deferred until snapshot and sequence-handling can be rigorously tested.
