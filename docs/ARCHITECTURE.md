# Architecture — Phase 1 baseline

## Principles
- Paper trading is the default; live execution is disabled unless explicitly enabled.
- Strategy research, risk validation, and exchange execution are separate boundaries.
- Exchange adapters must not be imported by strategy code directly.
- Every order intent will pass through the risk gate before an execution adapter.
- All timestamps are UTC internally; display timezone defaults to Asia/Tokyo.
- Secrets are environment-injected and never committed.

## Target components

```text
Market Data (Bitbank REST/WebSocket)
          |
          v
  Normalization & Storage
          |
          v
 Feature / Indicator Engine ---- News & Sentiment
          |                             |
          +----------> AI Research -----+
                         |
                Strategy Orchestrator
              /       |         \\
          Scalping  Intraday    Swing
              \\       |         /
                 Risk Gate
                    |
          Paper / Live Execution Adapter
                    |
             Portfolio & Ledger
                    |
             FastAPI Backend
                    |
          React Web Dashboard
```

## Repository layout (target)

- `src/sanny_crypto/api/`: HTTP routes and schemas
- `src/sanny_crypto/core/`: shared enums, errors, clocks
- `src/sanny_crypto/config.py`: validated configuration
- `src/sanny_crypto/market_data/`: exchange feeds and normalization (Phase 2–3)
- `src/sanny_crypto/strategies/`: independent strategy implementations (Phase 6–8)
- `src/sanny_crypto/risk/`: portfolio and order risk gates (Phase 9)
- `src/sanny_crypto/execution/`: paper/live adapters (Phase 12–13)
- `src/sanny_crypto/research/`: backtesting and validation (Phase 10–11)
- `tests/`: unit, integration, and safety tests
- `docs/`: architecture decisions and operations guides

## Phase 1 scope

Implemented: package skeleton, centralized settings, paper-first safety invariant, API health endpoint, shared trading enums, CI workflow, and foundation tests.

Not implemented yet: Bitbank credentials/connectivity, order placement, market-data ingestion, AI calls, persistent trading ledger, and live trading. These belong to later phases.
