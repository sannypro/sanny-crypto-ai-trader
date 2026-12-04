# Phase 6.12.6 — Gemini Flash-Lite fallback and persisted model audit

Date: 2026-12-04

## Goal

Make the Gemini-first paper decision path resilient to provider outages and structured-output failures, and make the exact model used observable in the private paper audit and the run Summary. This phase does not change the trading strategy or loosen any decision gate.

## Implementation

- Added `GEMINI_FALLBACK_MODEL`, defaulting to `gemini-3.5-flash-lite`, while retaining the configured primary `GEMINI_MODEL` (currently `gemini-3.8-flash`).
- When primary analysis or interpretation cannot produce valid structured output, the interpreter attempts the configured fallback. The primary path keeps its existing single bounded retry for transient HTTP 408/5xx failures; the fallback is attempted once as a separate model and does not recursively fall back.
- If both models fail, the analysis fails closed and the paper entry decision remains `NO TRADE`. Gemini context still cannot authorize an order: independent Python, walk-forward, news, microstructure and portfolio-risk gates remain mandatory.
- Successful assessments now carry `model_used` and `fallback_used`.
- The private JSON decision audit retains only those two additional metadata fields with the existing bounded assessment fields. Raw provider responses, prompts, credentials and unbounded error payloads remain excluded.
- Each run Summary reads the most recent private audit row, even when the hourly auto-entry gate means no new decision is due. It displays the last decision state, pair, model and fallback flag.
- `.env.example` and the paper workflow explicitly document/configure the fallback model. No database schema change or public endpoint was added.

## Verification so far

- CI #280 passed Ruff and 234 tests for the initial fallback implementation.
- CI #286 passed Ruff and 235 tests after adding persisted-audit and visible-model regression coverage.
- CI #289 passed Ruff and all 235 tests, including the latest private-audit-to-Summary read path. CI #293 also passed Ruff and all 235 tests on the documentation-updated main branch.
- Paper Run #23 completed its scheduled paper-position-management cycle and wrote its Summary. The one-hour auto-entry gate correctly skipped a new entry decision because the last decision was only about ten minutes old. Therefore Run #23 does not yet prove that the real Google API call used or succeeded on Flash-Lite.
- Run #23 reported paper cash of JPY 100,000, with zero paper orders, zero fills and zero open positions. No trade was forced.

## Remaining acceptance checks

1. CI #289 has passed with the runner/Summary audit-read change.
2. On the next naturally due hourly auto-entry decision, verify the real primary model result or fallback model result from the persisted audit.
3. Reconcile the audit with the paper ledger and retain the private table's RLS and denied public/anon/authenticated access.
4. Read-only Supabase check after Run #23 confirmed audit-table RLS enabled and SELECT denied to `anon`, `authenticated` and `PUBLIC`.
5. Preserve `TRADING_MODE=paper`, `LIVE_TRADING_ENABLED=false`, the JPY 100,000 virtual baseline, and the existing 3,600-second entry interval.

A green unit-test run verifies the failover contract, not Google's live model availability or strategy profitability.


## Phase 6.13.1 follow-on

The private decision analytics now also report bounded primary-versus-fallback model usage from the same recent audit sample. CI #302 passed Ruff and all 237 tests. Details: [Phase 6.13.1 — Bounded Gemini model-usage analytics](PHASE_6_13_1_GEMINI_MODEL_USAGE_ANALYTICS.md). Live provider fallback use remains pending a naturally due hourly entry decision.
