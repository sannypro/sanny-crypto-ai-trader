# Phase 6.13.1 — Bounded Gemini model-usage analytics

Date: 2026-12-04

## Purpose

Measure how often a persisted paper decision used the configured primary Gemini model or the Flash-Lite fallback, without exposing provider payloads or claiming more coverage than the audit sample supports.

## Metrics added

The existing private `get_auto_entry_decision_analytics` repository aggregation now reads the same bounded recent audit sample used for rejection-reason reporting (default maximum 500 decisions per period) and reports:

- `gemini_model_assessment_counts`: number of stored pair assessments by exact `model_used`.
- `gemini_decisions_with_model_metadata`: sampled decisions with at least one model-tagged assessment.
- `gemini_primary_model_decisions_count`: sampled decisions with at least one assessment marked `fallback_used=false`.
- `gemini_fallback_used_decisions_count`: sampled decisions with at least one assessment marked `fallback_used=true`.
- `gemini_fallback_decision_rate_pct`: fallback-using decisions divided by decisions with model metadata. It is `null` when there are no model observations, so the report renders N/A rather than a misleading 0%.
- Sample limit, sampled-decision count and a completeness flag for model usage, parallel to rejection-reason sample coverage.

A decision may contain more than one pair assessment, so model-assessment totals are not interchangeable with decision totals. A decision may also be counted in both the primary-model and fallback-used decision categories when different pair assessments used different models.

## Visibility and privacy

The GitHub Actions Summary now renders model assessment counts, primary/fallback decision counts, and fallback rate for today and the bounded all-time sample. When the sample is incomplete, the report says so. Raw Gemini content, prompts, credentials and market snapshots are not added to the output. No public endpoint or schema migration was added; the existing private JSON audit remains the source.

## Verification

- GitHub Actions CI #302 passed Ruff and all 237 tests.
- Regression tests cover primary/fallback counts, the bounded sample's completeness marker, and an undefined fallback rate when no model metadata exists.
- The existing Supabase audit table remains RLS-enabled with SELECT denied to `anon`, `authenticated` and `PUBLIC`.
- The current stored audit rows predate successful model-tagged assessments and therefore do not yet provide a live fallback success measurement.
- Paper Run #23 completed but did not run a new entry analysis because the persisted one-hour decision interval was not due. It retained JPY 100,000 virtual cash and zero orders, fills and open positions.

## Remaining forward-validation work

1. Observe a naturally due hourly paper decision and confirm whether the primary or Flash-Lite model produced a valid structured assessment.
2. Reconcile the model-usage metrics with the private audit rows and paper ledger.
3. Accumulate enough out-of-sample paper decisions before making reliability or profitability claims.

The model-usage report measures observed decisions; it does not predict returns or authorize trading.
