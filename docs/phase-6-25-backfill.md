# Phase 6.25 — Historical backfill integrity

## Scope

Harden the existing resumable historical-candle worker in `src/sanny_crypto/paper/runner.py`. The paper scheduler's `paper_scheduler_jobs` table remains the single source of truth for task claims, retries and completion. No second checkpoint table or parallel backfill scheduler is introduced.

## Correctness changes

- Validate every returned candle against the requested pair, interval and UTC calendar day before ingestion.
- Reject the entire response when it contains a wrong pair, wrong interval, out-of-day timestamp, invalid timestamp or duplicate timestamp. Rejected responses are not written to market history.
- Verify the exact returned timestamps exist in persistent market storage before marking the task completed. A same-day aggregate count is not sufficient evidence because other timestamps could make that count look complete.
- Treat missing exact timestamps as a retryable partial task. The next scheduler cycle can retry it under the existing retry interval and task budget.
- Preserve the bounded task budget, never-attempted-task priority, retry fairness, Bitbank public GET-only access, selector readiness thresholds and paper-only trading mode.

## Verification

Regression coverage verifies:
- Exact persisted timestamp lookup filters by pair, interval and closed-candle semantics.
- A daily count that matches the response size cannot hide missing requested timestamps.
- Out-of-scope responses are not ingested.
- Existing resumable-backfill and readiness behavior remains unchanged.

The walk-forward selector remains the final authority for market readiness. A completed daily task does not automatically make a pair eligible; the selector still checks required closed-candle counts, continuity, OHLC validity, freshness and timeframe overlap.

No live orders, forced paper trades, leverage or risk-gate bypasses are added.


## Follow-up: bounded session-pool headroom

Production logs after the initial two-connection pool change still showed SQLAlchemy
pool timeouts during concurrent dashboard reads (`/paper/performance` and
`/paper/shadow-trades`). The per-process Supabase session pool is therefore adjusted
to three connections, zero overflow, and a 30-second bounded wait. This leaves
connection growth capped while allowing the shared market/news/paper engine to serve
the scheduler plus a small amount of concurrent dashboard traffic. The change does
not create additional engines or alter Supabase credentials/pooler mode.


## Phase 6.27 — Gemini fallback diagnostics

The previous paper decision audits showed the Lite fallback model was used but did
not retain the primary Gemini model's error type/status when the Lite fallback
succeeded. The multi-provider wrapper now copies the inner Gemini interpreter's
safe provider-error metadata into the decision audit path. This is diagnostic only:
it does not change model order, fallback eligibility, trade permissions, or risk
gates. Future audits can distinguish primary-model HTTP/auth/quota/validation
failures from successful Lite fallback responses.

## Phase 6.28 — Provider diagnostics and pair-level resilience

- Preserve only structured Gemini quota metadata (quotaId, quotaMetric, numeric quota value, model/location dimensions and retry delay). Never store raw provider messages, response bodies, prompts or credentials.
- Distinguish daily, per-minute and per-second quota exhaustion when Google supplies a QuotaFailure; a generic HTTP 429 is not assumed to mean RPM.
- Accept OpenAI-compatible text content returned as either a plain string or a list of text parts.
- Record safe OpenRouter response failure codes (missing_choices, missing_message, content_not_text, empty_content, invalid_structured_output) and finish reason without logging response content.
- Treat an AI provider-chain failure as a pair-level rejection and continue scanning other eligible pairs. A failed pair is never passed to Python validation or execution; other pairs still require the unchanged Gemini/Python/walk-forward/risk gates.
- No provider order, trading cadence, capital, risk limits, paper-only mode or live-order permissions are changed.
