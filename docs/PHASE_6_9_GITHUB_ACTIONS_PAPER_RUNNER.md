# Phase 6.9 — Supabase persistence and GitHub Actions paper runner

## Purpose

Run the existing Gemini-first autonomous paper-entry and position-management services as a one-shot GitHub Actions job while keeping market events, news, paper balances, orders, fills, position controls, worker leases and scheduler cadence in the dedicated Supabase PostgreSQL database.

## Runtime and safety

- Workflow: `.github/workflows/crypto-paper-scheduler.yml`.
- Runs on a `*/5` minute UTC schedule (best-effort) and supports manual `workflow_dispatch`.
- Position management runs once per workflow execution. GitHub schedule delivery can be delayed; this is not a real-time or continuous stop-monitoring service.
- Autonomous paper entry remains limited to once per hour by the persisted scheduler job record.
- `TRADING_MODE=paper`, `LIVE_TRADING_ENABLED=false`; the runner rejects non-PostgreSQL storage and live mode.
- Gemini is mandatory for the runner. Missing `GEMINI_API_KEY` fails the workflow before a paper cycle.
- No signed Bitbank requests or exchange order endpoints are used. All fills remain virtual ledger entries.

## Required GitHub repository secrets

- `GEMINI_API_KEY`: Google AI Studio Gemini API key.
- `DATABASE_URL`: Supabase **Session pooler** (IPv4) connection URI, port 5432. The app normalizes `postgresql://` to SQLAlchemy's `postgresql+asyncpg://` driver and translates `sslmode` to asyncpg SSL configuration. Pooler hosts use SSL. Keep the password URL-encoded.

## Database initialization and access

The application creates its SQLAlchemy storage tables on first startup in the dedicated Crypto project. PostgreSQL initialization enables RLS on every internal trading table. No anon/authenticated RLS policies or Data API grants are created; the private PostgreSQL credential is used only by the GitHub runner. SQLite remains supported for local unit tests.

The paper ledger initializes its virtual JPY starting balance only if the account does not already exist. Later runs preserve its balance and history.

## Market-data preparation

Before each paper cycle the runner:
1. Refreshes configured RSS news sources.
2. Finds up to the top three currently eligible Bitbank JPY spot pairs from the scanner.
3. Refreshes today's 1m/5m/15m candles for those pairs.
4. Checks the stored closed history against the selector coverage floor (9,600 1m, 1,800 5m and 600 15m candles). If coverage is insufficient, it performs a bounded ten-calendar-day historical backfill. Backfill attempts are persisted and throttled to once per pair per six hours; partial or failed coverage does not enable an entry.

Historical backfill uses public market data only and is repeatable because candle event IDs are deduplicated. If the selector, Gemini, Python confirmation, market data, or risk gates do not all pass, the result remains NO TRADE.

## Monitoring and limitations

The workflow prints a sanitized JSON summary containing news refresh, candle refresh/backfill, history readiness, position management, Gemini-first auto-entry results and scheduler status. It never prints environment variable values.

GitHub Actions is a best-effort scheduled runner, not an always-on worker: the five-minute cron may be delayed or skipped by GitHub Actions scheduling. It is suitable for paper validation only. Do not use it as the sole execution or exit manager for live funds.
