# Dashboard authentication rate limiting

The dashboard password and one-time setup endpoints now apply a per-client authentication throttle:

- The first four failed attempts in a 15-minute window return their normal authentication error.
- The fifth failed attempt starts a 15-minute temporary block and returns HTTP 429 with a `Retry-After` header.
- Successful setup or login clears the current client's failure counter.
- The same throttle protects the one-time setup-token check, not just password login. First-time setup additionally requires a configured `PAPER_DASHBOARD_SETUP_TOKEN` (minimum 32 characters), sent as `X-Dashboard-Setup-Token`.
- The limiter uses the ASGI client's peer address and does not trust a caller-supplied forwarding header.

## Operational limitation

The current limiter is in application-process memory. It is intentionally dependency-free, but its counters reset when the process restarts and are not shared between multiple application instances or workers. It is a useful first layer, not a substitute for a shared Redis/Postgres-backed limiter when deploying multiple workers or replicas. Keep the dashboard behind HTTPS and use a unique, high-entropy dashboard password. First-time password setup requires the separately configured high-entropy `PAPER_DASHBOARD_SETUP_TOKEN`; anyone without that token cannot claim an uninitialized dashboard. The production database already has a dashboard credential, so normal access remains password login; do not clear that credential unless you intend to re-open first-time setup.

This change does not alter paper trading, the ledger, scheduler, or exchange connectivity. All trading remains in paper mode unless separately configured; live trading is not enabled by this change.
