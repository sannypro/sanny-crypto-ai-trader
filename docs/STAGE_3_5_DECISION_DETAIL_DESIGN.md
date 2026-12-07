# Stage 3.5 — Compact Decision Summaries and Detail-on-Demand

Status: implementation and isolated validation passed on code commit `866716f8b3140b5630d80fdfadb9add304c31dd3`. The authenticated detail endpoint, versioned compact projection, nullable schema migration, compact paginated read path, legacy compatibility, and dashboard lazy-loading are implemented. The synthetic payload-size regression test confirms the compact list row is smaller than the full detail record. No production payload or egress claim is made.

## Baseline and source findings

- Stage 3.4 is merged to `main` as `33741c26ebe7f2005bb91ce658f3c09ee4fa335c` and its Render deployment is live.
- The authenticated `GET /api/v1/paper/activity` endpoint currently returns every selected audit row, including `gemini_assessments_json`, `python_validations_json`, `rejection_reasons_json`, and `execution_summary_json`.
- `SQLAlchemyPaperLedgerRepository.list_auto_entry_decision_page()` currently selects the full audit table row for each page.
- The dashboard's `buildDecisionRecords()` and `renderPairDecision()` expand the AI/Python arrays into coin-level records and render full evidence immediately inside each decision card. Thus the initial page transmits and renders detail that users may never open.
- The activity endpoint and the future detail endpoint must both continue to use `require_dashboard_auth`; IDs must be validated and detail lookup must be scoped to the private audit table. No public read path is acceptable.
- Existing audit evidence is private, bounded at ingestion, and must remain unchanged and available. No history deletion, truncation, or lossy rewrite is in scope.

## Proposed design

1. Preserve the existing audit row as the canonical, complete evidence record.
2. Add a compact, versioned summary projection for each newly persisted audit. It should contain only list-level fields needed to show cycle state, timestamp, eligible/evaluated counts, selected pair/strategy, and per-pair status/filter metadata (pair, AI presence/model and broad signals, Python state, selected/blocked flags, and compact reason codes).
3. Keep verbose AI thesis/observations, full risk details, complete Python evidence, execution payload, and complete rejection evidence exclusively behind an authenticated detail request.
4. Add an authenticated detail endpoint keyed by the existing 32-character lowercase-hex `audit_id`. It returns the original complete audit evidence, not a reconstructed or abbreviated substitute.
5. Keep cursor pagination, deterministic ordering, first-page analytics, and the 20/100 page bounds unchanged.
6. For legacy rows without a summary projection, use a compatibility path that derives a compact summary from the existing canonical row while preserving the original detail endpoint. Measure this legacy path separately; do not perform an unapproved bulk backfill.
7. Keep all new persisted data in the existing private audit boundary with RLS/grant protections. Any additive schema migration must be nullable/backward-compatible, idempotent, and covered by SQLite/PostgreSQL tests. Do not create a Supabase development branch or run a production migration as part of isolated validation.

## Acceptance and measurement

- Compare serialized JSON byte counts for identical representative fixtures: current full-row list response, compact list response, and one detail response. Label all fixture measurements synthetic.
- Verify compact list pages do not contain full AI thesis/observations, complete Python arrays, or execution/risk detail.
- Verify the detail endpoint returns byte-for-byte-equivalent JSON values for the original stored evidence fields.
- Verify authentication, malformed/unknown IDs, cross-account/private boundary assumptions, cursor paging, and legacy-row compatibility.
- Verify dashboard search/filter/sort, expand/collapse, keyboard/accessibility behavior, mobile layout, and stale-response handling remain correct. Detail fetches must be deduplicated per open audit and must not leak across logout/session changes.
- Run Ruff, full pytest, dashboard Tailwind build, secret-history audit, GitGuardian, and relevant isolated PostgreSQL regression workflows on the exact branch head.
- Report synthetic API payload savings separately from production endpoint telemetry and Supabase egress. No profitability, trading-strategy, risk, paper-ledger, scheduler, or exchange behavior changes are allowed.

## Guardrails

- `TRADING_MODE=paper` and `LIVE_TRADING_ENABLED=false` remain mandatory.
- No production Supabase reads/writes for benchmarks, no production data backfill, and no Supabase development branch.
- No Render deployment until the isolated implementation has passed exact-head validation and the deployment is explicitly approved.
- Do not claim Stage 3.5 complete until code, exact-head validation, and deployment/observation status are reported separately.
