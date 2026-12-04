# Phase 6.10.1 — Bounded retry for transient Gemini failures

## Scope

The Gemini primary market-analysis call now makes at most one retry after a narrowly defined transient HTTP failure: 408, 500, 502, 503 or 504. The retry waits one second and creates a fresh provider client. Both the failed client and the successful client are closed before the analysis proceeds.

## Explicit no-retry cases

Authentication and configuration failures, invalid requests, missing models, malformed structured output and rate limits (including HTTP 429) are not retried. This avoids repeating calls when the likely cause is credentials, request shape, quota or response validation rather than a transient server issue.

## Safety invariants

- The retry only repeats the read-only Gemini analysis request; it never submits an order.
- A second failure remains a Gemini interpretation error and the candidate is NO TRADE.
- Python strategy validation, walk-forward selection and paper execution remain blocked until Gemini returns a valid structured analysis.
- No automatic model fallback is introduced.
- The one-hour paper-entry interval, risk limits, paper balance, order path and live-trading-disabled setting are unchanged.

## Verification

Tests verify: one transient 503 followed by success; two transient 503 failures still fail closed; HTTP 429 is attempted only once; safe provider diagnostics exclude raw provider messages; and provider clients are closed on both retry and terminal-failure paths.
