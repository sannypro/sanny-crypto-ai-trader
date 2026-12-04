# Phase 6.12.5 — Visible paper reports and Gemini validation diagnostics

Date: 2026-12-04

## Visible run report

Each one-shot GitHub Actions paper cycle appends a Markdown report to the workflow run's Summary tab through `GITHUB_STEP_SUMMARY`.

View it at **Actions → Crypto paper scheduler → select a run → Summary**.

The report contains the paper account balance and ledger metrics, equity only when fresh marks are available, decision counts/rates, latest auto-entry state, Gemini's bounded descriptive thesis, Python validation summaries, rejection reasons, open positions, recent simulated orders, position management and candle/backfill readiness. It never prints API credentials or raw Gemini request/response bodies.

Paper Run #20 completed successfully and emitted the marker `paper_run_summary_written`. Its report recorded:
- Paper mode; live trading disabled.
- Initial/current virtual cash: JPY 100,000.
- Orders, fills and open positions: 0.
- One persisted decision, state `no_trade`.
- Reason: `gemini_primary_analysis_failed:GeminiInterpretationError:ValidationError`.
- All three prepared pairs (BTC/JPY, XRP/JPY and ETH/JPY) met the walk-forward historical candle count thresholds.
- News refresh fetched 75 items, inserted 3 new articles, and had no failed sources.

This confirms reporting works. It does not show a profitable trade or a completed entry.

## Gemini validation diagnostic improvement

Paper Run #20 exposed a Gemini structured-output `ValidationError`. Paper Run #21 then exposed a separate provider-side `ServerError` with HTTP 503 after the bounded retry. This confirms the recent failures are not a single root cause: one was response validation; the next was a transient Gemini service failure.

The integration now:
- Parses the response's JSON text directly with Pydantic instead of touching the SDK's `.parsed` accessor, so SDK-side parsed-property behavior cannot mask the actual validation path.
- Retains only bounded Pydantic field paths and error-type codes on validation failures; rejected values, validation messages and raw response text are never persisted.
- Applies a 90-second HTTP request timeout to both Gemini analysis paths.
- Disables nested SDK retries for those clients; the application's existing one-retry policy remains the only explicit retry for transient 408/5xx failures. HTTP 429 is still not retried.

Run #21's final reason was `GeminiInterpretationError:ServerError:http_503`, not a validation error. This points to Gemini service availability for that run; it does not prove the model/schema configuration is invalid. The next paper-only cycle will verify the timeout and parsing changes against the real provider.

## Verification

- CI run #269 completed successfully.
- Ruff: all checks passed.
- Pytest: 232 passed.
- Paper Run #21 completed with `NO TRADE` because Gemini returned HTTP 503 after the bounded retry.
- Supabase read-only verification after Paper Run #20:
  - RLS enabled on `paper_entry_decision_audits`.
  - SELECT denied to `anon`, `authenticated` and `PUBLIC`.
  - Initial and current paper cash: JPY 100,000.
  - Orders: 0; fills: 0; open positions: 0.
  - Two private decision audits exist: one records the earlier validation failure, and one records the HTTP 503 failure.

## Still pending

1. Run one normal paper cycle with the direct-JSON parsing and 90-second timeout patch.
2. Confirm whether Gemini returns a valid structured response or a clear bounded error.
3. Reconcile the new run's Summary with Supabase audit and ledger totals.
4. Continue observation across naturally due hourly decisions. Never force a fill or use a test trade in the live paper account.


## Phase 6.12.6 addendum — Gemini Flash-Lite fallback and model audit

The primary Gemini integration now has a separately configurable `GEMINI_FALLBACK_MODEL` (default `gemini-3.5-flash-lite`). If primary analysis/interpretation fails at the provider or structured-output layer, the interpreter attempts the fallback once after the existing bounded transient retry policy. Successful assessments record `model_used` and `fallback_used`; the private JSON audit stores only these safe fields in addition to the existing bounded assessment fields. The GitHub Actions Summary displays the most recent persisted model/fallback result, including when the hourly entry gate skips a new decision. Raw responses, prompts and credentials remain excluded.

CI #280 passed 234 tests; CI #286 passed 235 tests. CI #289 is validating the latest read-from-audit Summary wiring. Paper Run #23 completed with cash JPY 100,000, zero orders/fills/open positions. It did not run a new Gemini decision because the persisted one-hour entry interval was not due, so live Flash-Lite use remains pending the next naturally due cycle. Do not force an entry or shorten the cadence.
