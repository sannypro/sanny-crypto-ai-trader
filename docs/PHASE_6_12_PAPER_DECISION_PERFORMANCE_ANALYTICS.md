# Phase 6.12 — Paper Trading Decision & Performance Analytics

## Status

Phase 6.12.1 baseline verification, Phase 6.12.2 ledger-derived performance regression coverage, Phase 6.12.3 private decision-to-fill attribution, and Phase 6.12.4 private decision analytics aggregation are complete. Phases 6.12.5–6.12.6 reporting and Gemini fallback implementation are deployed with CI coverage; live fallback verification, PostgreSQL reconciliation and naturally due hourly forward observation remain pending.

## Goals

1. Measure paper-trading outcomes from the persisted ledger, not from Gemini commentary or estimated strategy claims.
2. Attribute each simulated entry and exit to its decision audit where the data is available.
3. Separate realized P&L, unrealized mark-to-market P&L, fees, turnover, and open exposure.
4. Report decision quality: eligible pairs, evaluated pairs, no-trade frequency, rejection reasons, selected strategies, and the number of decisions that led to simulated fills.
5. Keep all audit evidence private. Do not add an unauthenticated endpoint that returns private Gemini/Python decision evidence.
6. Preserve paper-only operation, existing hourly cadence, risk gates, and the virtual starting balance.

## Implementation sequence

### 6.12.1 — Baseline and contract review
- Verify Phase 6.11 schema, sanitization, PostgreSQL grants, and CI.
- Capture a baseline of account cash, positions, orders, fills, decision audits, and scheduler state.
- Confirm that missing audit rows before the next due cycle are expected.

### 6.12.2 — Ledger-derived performance consistency (verified 2026-12-04)
- Reviewed existing /paper/performance calculations against ledger entries and realized exits.
- Added regression tests for fee-inclusive P&L, partial exits, realized losses, open-position marks, zero trades, and unavailable/stale marks.
- Confirmed report labels distinguish SELL-fill statistics from completed round trips.
- GitHub Actions CI run #238 passed Ruff and all 222 tests. See [Phase 6.12.2 verification](PHASE_6_12_2_LEDGER_RECONCILIATION_TESTS.md).

### 6.12.3 — Private decision-to-fill attribution (verified 2026-12-04)
- The private audit execution summary now records the ledger `paper_order_id` and its related `paper_fill_id` where an order exists.
- No schema migration, new public endpoint, raw provider response, prompt, API key or market snapshot was introduced.
- A regression test confirms that both identifiers match the actual order/fill records.
- GitHub Actions CI run #241 passed Ruff and all 223 tests. See [Phase 6.12.3 verification](PHASE_6_12_3_DECISION_TO_FILL_ATTRIBUTION.md).
- Audit persistence remains best-effort; failure does not reverse a completed paper fill.

### 6.12.4 — Decision analytics aggregation (verified 2026-12-04)
- Added a private repository aggregation for current Asia/Tokyo day and all-time decision outcomes.
- Exact SQL aggregates include state counts, NO TRADE rate, selected strategies, eligible/evaluated pair totals, and paper order/fill link conversion.
- Rejection-reason details are limited to the newest 500 audit rows per period and explicitly report when the sample is incomplete.
- Realized P&L and exit statistics are included at account level only. The current realized-exit ledger has no source decision/order ID, so individual exit attribution is not guessed.
- No public endpoint, schema migration, or audit-table privilege change was introduced.
- GitHub Actions CI run #247 passed Ruff and all 226 tests. See [Phase 6.12.4 verification](PHASE_6_12_4_PRIVATE_DECISION_ANALYTICS.md).

### 6.12.5 — Visible run reporting, verification and forward observation (reporting code verified 2026-12-04)
- Each one-shot GitHub Actions paper cycle now writes a human-readable Markdown report to the workflow run's Summary tab through `GITHUB_STEP_SUMMARY`.
- The report includes paper account metrics, fresh-mark equity when available, open positions, recent paper orders, scheduler/position-manager results, the latest Gemini summary, independent Python validation, rejection reasons, daily/all-time analytics and market-data/backfill readiness.
- Reporting is best-effort and cannot stop the paper cycle. Missing or stale market marks are labelled unavailable instead of being treated as zero unrealized P&L.
- Added isolated renderer/writer tests. GitHub Actions CI run #252 passed Ruff and all 229 tests.
- View it at **Actions → Crypto paper scheduler → latest run → Summary**. A newly generated report appears after the next crypto runner invocation; the older runs do not gain retroactive summaries.
- Still pending: verify the first post-change paper-run Summary, re-verify PostgreSQL RLS/grants after runtime startup, observe at least one naturally due hourly entry decision, and compare analytics with persisted ledger totals. Never shorten cadence or force an order for a demo.

## Safety invariants

- TRADING_MODE=paper
- LIVE_TRADING_ENABLED=false
- No exchange private API, signing, live order placement, or cancellation.
- No forced trades and no fabricated profits.
- Existing risk sizing, daily-loss lock, position limits, microstructure checks, and one-hour auto-entry interval remain unchanged.
- A strategy is not promoted based on a small sample or a single profitable trade.

## Exit criteria

Phase 6.12 is complete only when analytics reconcile to the paper ledger, decision attribution is bounded and private, all automated tests pass, PostgreSQL access controls are verified, and the report explicitly distinguishes realized from unrealized performance. Profitability is not an exit criterion; it must be demonstrated by a sufficiently long, out-of-sample paper-forward record.


### 6.12.6 — Gemini Flash-Lite failover and auditable model selection (implementation in progress)
- Added a configurable `GEMINI_FALLBACK_MODEL` defaulting to `gemini-3.5-flash-lite` for primary provider or structured-output failures.
- Persisted bounded `model_used` and `fallback_used` metadata in the existing private JSON audit; unapproved response fields are still discarded.
- Extended the run Summary to show the last persisted model/fallback state even when the scheduler's one-hour entry gate skips a new decision.
- CI #280 passed Ruff and 234 tests; CI #286 passed Ruff and 235 tests. CI #289 passed Ruff and 235 tests for the Summary read path; CI #293 also passed Ruff and 235 tests after documentation updates.
- Paper Run #23 confirms the hourly gate was preserved and the paper ledger remained at JPY 100,000 with no orders/fills/open positions. A naturally due decision is still required to verify real API fallback behavior.

## Next stage after 6.12 exit criteria

### Phase 6.13 — Controlled paper-forward evidence and model reliability review
- Collect naturally due hourly paper decisions without forcing orders or changing the cadence.
- Reconcile primary/fallback model outcomes, error classes, decision audits, NO TRADE reasons and ledger totals.
- Review strategy and model reliability only over a sufficiently large out-of-sample paper-forward sample; a single fallback success or trade is not evidence of profitability.
- Keep model commentary descriptive and retain all deterministic Python, walk-forward, news, microstructure and portfolio-risk gates.


### 6.13.1 — Bounded Gemini model-usage analytics (implemented; CI verified 2026-12-04)
- Extended the existing private decision analytics with per-model assessment counts, primary-model decisions, fallback-used decisions and fallback decision rate.
- Metrics share the newest bounded audit sample (maximum 500 per period) and include sampled-row/completeness metadata; model-assessment counts are not represented as decision counts.
- Fallback rate is undefined when there are no model-tagged assessments and is rendered as N/A, not 0%.
- GitHub Actions CI #302 passed Ruff and all 237 tests. See [Phase 6.13.1 verification](PHASE_6_13_1_GEMINI_MODEL_USAGE_ANALYTICS.md).
- No public endpoint, schema change or raw provider data was introduced.
- Remaining: verify the real primary-or-fallback model on a naturally due hourly paper decision and reconcile it with the private audit/ledger.
