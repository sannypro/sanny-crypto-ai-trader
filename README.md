# Sanny Crypto AI Trader

A modular, safety-first cryptocurrency trading research and paper-trading platform. Initial exchange target: Bitbank. Initial market: spot. Default execution mode: paper.

## Safety status

**Live trading is disabled by default.** Phase 1 has no exchange client and cannot submit orders. Do not add exchange secrets to source files or commit `.env`.

## Quick start

```bash
python -m venv .venv
source .venv/bin/activate  # Windows: .venv\\Scripts\\activate
python -m pip install -e '.[dev]'
cp .env.example .env
uvicorn sanny_crypto.main:app --reload
```

Open `http://127.0.0.1:8000/docs` or `http://127.0.0.1:8000/api/v1/health`.

## Tests

```bash
ruff check .
pytest
```

## Configuration

Copy `.env.example` to `.env`. Defaults are safe: `TRADING_MODE=paper` and `LIVE_TRADING_ENABLED=false`. Never commit API keys. Later Bitbank integration will use spot-only keys with withdrawal permission disabled.

## Roadmap

See [Architecture](docs/ARCHITECTURE.md). Phase 1 builds the foundation only; exchange connectivity and trading strategies are later milestones.
