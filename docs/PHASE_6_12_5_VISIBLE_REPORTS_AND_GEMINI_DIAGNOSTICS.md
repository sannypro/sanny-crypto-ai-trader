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

The first post-reporting paper cycle exposed a generic Gemini structured-output validation failure. The code now extracts only bounded Pydantic field paths and error-type codes from validation exceptions. These safe fields are appended to the NO TRADE reason, with no rejected input values, validation messages, raw response text, prompt, API key or credentials.

The official Google Gen AI Python SDK documentation confirms Pydantic models are supported as `response_schema`; that does not establish the cause of this particular runtime validation failure. The precise failing field is pending the next paper-only runner cycle, which will emit the expanded diagnostic.

## Verification

- CI run #259 completed successfully.
- Ruff: all checks passed.
- Pytest: 231 passed.
- Supabase read-only verification after Paper Run #20:
  - RLS enabled on `paper_entry_decision_audits`.
  - SELECT denied to `anon`, `authenticated` and `PUBLIC`.
  - Initial and current paper cash: JPY 100,000.
  - Orders: 0; fills: 0; open positions: 0.
  - One private decision audit exists, with state `no_trade`.

## Still pending

1. Run one more normal paper cycle after this diagnostic patch, preserving the one-hour entry gate and all risk checks.
2. Inspect the new field-level NO TRADE reason and correct the actual schema/response issue only after identifying it.
3. Reconcile the new run's Summary with Supabase audit and ledger totals.
4. Continue observation across naturally due hourly decisions. Never force a fill or use a test trade in the live paper account.
