# Phase 6.9 — Supabase persistence and GitHub Actions paper runner

## Purpose

Run the existing Gemini-first autonomous paper-entry and position-management services as a one-shot GitHub Actions job while keeping market events, news, paper balances, orders, fills, position controls, worker leases and scheduler cadence in the dedicated Supabase PostgreSQL database.

## Runtime and safety

- Workflow: `.github/workflows/crypto-paper-scheduler.yml`.
- Runs on a `2/5` minute UTC schedule (UTC minutes 2, 7, 12, …; best-effort) and supports manual `workflow_dispatch`.
- Position management runs once per workflow execution (best-effort about every five minutes). GitHub schedule delivery can be delayed or skipped; this is not a real-time or continuous stop-monitoring service. The Render process also runs a 15-second manager loop only while its service instance is awake; the current Render Free plan can sleep.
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
2. Finds the full scanner-eligible Bitbank JPY spot universe (configured hard capacity: 200). If the scanner candidate set is truncated or eligible count exceeds capacity, the cycle fails closed; it does not select from a partial universe.
3. Refreshes today's 1m/5m/15m candles for those pairs.
4. Checks stored closed history with the exact same `SelectionDataReadiness` evaluator used by the walk-forward selector: minimum 9,600 1m, 1,920 5m and 640 15m candles, valid closed OHLC, monotonic timestamps, bounded gaps, common overlap and fresh latest 1m close. If coverage is insufficient, it performs bounded resumable historical backfill. Backfill attempts are persisted; partial or failed coverage does not enable an entry.

Historical backfill uses public market data only and is repeatable because candle event IDs are deduplicated. If the selector, Gemini, Python confirmation, market data, or risk gates do not all pass, the result remains NO TRADE.

## Monitoring and limitations

The workflow prints a sanitized JSON summary containing news refresh, candle refresh/backfill, history readiness, position management, Gemini-first auto-entry results and scheduler status. It never prints environment variable values. Gemini primary and its configured Lite model are attempted first; only if that Gemini chain fails does the multi-provider layer attempt enabled Groq fallbacks and then OpenRouter. Provider failures fail closed to NO TRADE.

GitHub Actions is a best-effort scheduled runner, not an always-on worker: the five-minute cron may be delayed or skipped by GitHub Actions scheduling. It is suitable for paper validation only. Do not use it as the sole execution or exit manager for live funds.


## Current verification snapshot

Production commit: `3e1f409fd45f12a76c8ee71b181460e705a9260b` (Render deployment reported `live` on 2026-12-05 08:45 JST). The latest main CI run passed Ruff and 270 tests. The dashboard credential table has RLS enabled and no SELECT privilege for `anon`, `authenticated` or `PUBLIC`.

The first autonomous-entry cycle after the new 200-pair capacity must still be observed. The last persisted entry run occurred at 08:10 JST under the previous capacity setting; do not treat it as proof that all eligible pairs were evaluated under the new configuration. The hourly entry cadence was left unchanged.
