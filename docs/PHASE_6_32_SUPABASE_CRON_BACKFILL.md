# Phase 6.32 — Supabase Cron-triggered historical backfill

## Why

The Render service currently runs on the Free web-service plan. Free web services can spin down after 15 minutes without inbound traffic, so an in-process five-minute background loop cannot be relied on to complete a multi-hour historical backfill when the dashboard is idle.

## Design

- Keep the existing bounded HistoricalBackfillWorker and persistent per-task database claims.
- Add a token-protected POST /api/v1/market-data/backfill/cycle endpoint. It executes exactly one bounded cycle (maximum 12 pair/date/timeframe tasks).
- Reuse the existing BACKFILL_ADMIN_TOKEN setting and X-Backfill-Token header. The token is stored in Render environment variables and Supabase Vault; it is never committed to the repository or returned in API responses.
- When BACKFILL_ADMIN_TOKEN is configured, disable the in-process backfill loop and let Supabase Cron trigger one cycle every five minutes. Without the token, the existing local worker loop remains the default.
- Use an in-process cycle lock to avoid duplicate triggers within one service instance. Existing persistent task claims remain the cross-process coordination layer.
- Supabase Cron uses pg_cron plus pg_net to send the authenticated HTTP request. The job history cleanup retains only the latest seven days.

## Safety

- Public Bitbank market-data GET requests only.
- No private Bitbank account endpoints, orders, withdrawals, paper entries, or live execution.
- Existing scanner trade eligibility, Python strategy gates, Gemini checks, portfolio risk controls, and 12-task cycle budget are unchanged.
- The endpoint returns only the bounded cycle summary; it does not expose secrets or account data.
