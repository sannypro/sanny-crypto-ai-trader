# Phase 6.33 — GitHub Actions backfill scheduler

## Why

Supabase pg_cron could not start its scheduled job in this hosted project (repeated job startup timeouts), and the managed Postgres configuration needed to change its local connection mode is not available through the connected project controls. The in-process Render Free worker also cannot be relied on to run continuously while the service is idle.

## Design

- Use a dedicated GitHub Actions workflow every five minutes to trigger one bounded historical backfill cycle on Render.
- Standard GitHub-hosted runners are free and unlimited for public repositories; the 2,000-minute GitHub Free allowance applies to private repositories.
- The workflow uses its automatically issued, short-lived GITHUB_TOKEN with actions:read permission. No permanent GitHub secret is required.
- Render verifies the token against the GitHub Actions run API and checks repository, workflow path, event, branch, and in-progress status before starting a cycle.
- The token is never stored by Render or written to logs. The endpoint uses the existing in-process cycle lock and persistent per-task claims.
- When BACKFILL_GITHUB_ACTIONS_MODE is true, the local backfill loop is disabled; otherwise the existing local worker remains the fallback.

## Safety

- One bounded batch per verified workflow run, maximum 12 tasks.
- Public Bitbank market-data endpoints only; no private account reads, orders, withdrawals, or live trading.
- Existing entry and portfolio risk gates are unchanged.
- GitHub workflow concurrency prevents overlapping scheduler runs.
