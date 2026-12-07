# Sanny Crypto AI Trader — Next-Stage Roadmap & Chat Handoff

**Repository:** `sannypro/sanny-crypto-ai-trader`  
**Default branch:** `main`  
**Audit snapshot:** 2026-12-06 (UTC)  
**Purpose:** Persistent project plan and restart context for future ChatGPT conversations.

> This document records the state observed during the 2026-12-05 audit. Production counts and deployment state are snapshots, not guarantees about the current state. A future session must re-check GitHub, Render, Supabase, and logs before claiming that a task is complete.

## 1. Project identity and operating constraints

- Render service: `srv-dc992o7lk1mc73e6o2og`
- Render workspace: `tea-dc8bflqjnfac73ed8ipg`
- Dashboard: https://sanny-crypto-ai-trader.onrender.com
- Supabase project: `zseotgdiktzgidbuncjt`
- Exchange/data provider: Bitbank; public market-data integration exists.
- AI preference: Gemini-first, with configured provider fallback framework.
- Trading mode: paper trading only.
- **Live trading must remain disabled.** Do not enable it without the user's explicit, informed authorization and a separate safety review.
- Never create fake fills, manually alter ledger rows to simulate success, or loosen risk controls merely to increase trade frequency.
- Never ask the user to paste API secrets into chat. Use secure Render environment variables. Bitbank private API permissions must be Read Only (`参照`); no trading or withdrawal permissions.
- The user primarily works from an iPhone and prefers concise Bangla/Banglish instructions. When asking them to perform a UI step, give precise tap-by-tap directions.
- Treat a CI pass as code/test evidence, not proof of profitability or end-to-end production correctness.

## 2. Audit findings observed on 2026-12-05

### Confirmed at the time of audit
- GitHub CI run for commit `abb1f1b4d6309cd23d28afcd7df8c0008ac048d1` completed successfully.
- Render deployment `dep-dca9b07pdutc7384j09g` was Live for that commit.
- Render service was configured for automatic deploys from `main`, one instance, Free plan, Virginia region.
- Supabase public tables had RLS enabled; the inspected table grants did not show `anon` or `authenticated` privileges.
- The database contained market events for 43 JPY pairs.
- In a strict candle coverage query, 17 pairs met the 1m/5m/15m candle-count thresholds; only 6 also had a 1m candle within the latest five-minute window.
- The paper ledger snapshot showed initial cash ¥100,000, no paper orders, no fills, no open positions, and no realized exits.
- There were 48 shadow outcome records; none were fully resolved in the inspected query.
- The latest inspected decision audit contained stale 1m candle and unavailable entry/ATR rejections for several pairs, plus legitimate strategy-condition rejections for other pairs.
- The `autonomous-paper-entry` scheduler row was still marked `running` with an older completion timestamp. This is a production reliability issue to investigate, not proof of a specific root cause.
- Render environment variable names included `BITBANK_API_KEY` and `BITBANK_API_SECRET`; variable names alone do not prove that valid credentials are present or that private authentication works.
- Code inspection found a private Bitbank read-only account client/endpoint path, but a successful authenticated production smoke test and account-balance dashboard were not verified.
- A prior Render log contained a SQLAlchemy QueuePool timeout (`QueuePool limit of size 3 overflow 0 reached`). A later short error-log query returned no entries, but the issue still needs monitoring and load testing.
- Security documentation/code inspection raised a first-time dashboard bootstrap-token verification question. Verify the current setup route and configuration before calling this fixed.
- A manual-only Git history secret-cleanup workflow exists. Its successful execution was not verified in the audit. Check workflow runs and rotate any credential that was ever committed.

### Latest execution update — 2026-12-06 (UTC)

- **Stage 7.2 completed:** PR #35 merged as commit `a718df2ca28b3cf9d82a319d136c86f76f3c914d`; PR CI and post-merge main CI passed (Ruff + pytest). Render deployment `dep-dca9jqcipgvc73a630v0` is Live. First-time dashboard password setup now requires a separate `PAPER_DASHBOARD_SETUP_TOKEN` (32+ characters) in `X-Dashboard-Setup-Token`. Existing dashboard credentials and login path were not changed; the production setup token is not needed for the already-initialized database.
- **Stage 7.1 remains incomplete:** GitHub API reports `main` is not protected and required checks are disabled. No workflow-dispatch run exists for the all-branches/all-tags history rewrite. Do not run it without a separate explicit user authorization because it rewrites public Git history and force-pushes all refs. Secret/code scanning alert status could not be verified through the available API path; an empty keyword search is not proof of clean history. Bitbank permission mode has not been independently verified.
- **Stage 8 production recheck:** At DB time `2026-12-05 23:17:46 UTC`, `autonomous-paper-entry` had been reclaimed after its 15-minute stale timeout and a new run was active with a valid `paper-position-manager` lease through `23:20:16 UTC`. Its last completed/successful run was still `21:49:19 UTC`, and the latest decision audit remained `21:44:33 UTC`. Recheck completion/audit after the current lease expires; do not manually edit the scheduler row or ledger.
- A single Render `QueuePool limit of size 3 overflow 0 reached` error was observed at `23:11:18 UTC` during the rolling deployment, at scheduler `claim_scheduler_job` pool checkout. The deployment later became Live and the subsequent queried post-deploy error-log window returned no matches. This is not yet a proven recurring failure.
- App-only `pg_stat_statements` (excluding MCP/admin-query comments) shows the candle-history ORM read as the main repeated data query: 8,489 calls, ~392 ms mean, 31.8 s max, ~23.8 million rows returned cumulatively. The loader was requesting 3× its per-timeframe candle limit even though SQL already deduplicates revisions before applying LIMIT, and it fetched three timeframes concurrently. The current reliability change reduces each request to the exact requested limit and serializes the three timeframe reads; background backfill and refresh concurrency are being made configurable with a conservative default of 1. This is a measured code-load reduction, not yet a production-verified QueuePool fix.
- `market_events` was ~260 MB / ~479,700 live rows at the inspected snapshot. Keep future diagnostics bounded; several very slow aggregate SQL requests had `POST /mcp` tags and were diagnostic queries, not application queries.

### Stage 9 runtime evidence — 2026-12-06 01:22 UTC

- A bounded 8-day SQL coverage snapshot found 43 pairs with candle history. Only 19 met the raw minimum counts (9,600 × 1m, 1,920 × 5m, 640 × 15m); 24 were short. None of the 19 history-qualified pairs had a fresh 1m candle (freshness threshold 6 minutes); their 1m candles were about 95–104 minutes old. This is a data-ingestion/freshness blocker, not a strategy rejection.
- The Render logs show the worker's recent-candle refresh made 129 requests and selected 78,303 rows, all reported as duplicates with zero failures. Historical backfill also repeatedly fetched complete daily windows that were all duplicates. The app process then shut down at 23:54 UTC and did not start again until 01:22 UTC; the service is on Render Free. This is consistent with the free-service idle sleep window, but treat that as a likely explanation pending a dedicated uptime check. During the sleep, data naturally becomes stale; do not bypass the freshness gate.
- Stage 9 API code originally ran up to four readiness inspections concurrently despite the shared three-connection Supavisor pool. The next change adds a separate bounded `MARKET_DATA_API_READINESS_CONCURRENCY` setting (default 1) and tests that the market-wide readiness endpoint honours it.
- Existing readiness evaluation already checks per-pair 1m/5m/15m counts, closed candles, monotonic timestamps, large gaps, common overlap, and latest 1m freshness. Current production result means no pair should be passed to strategy analysis until fresh data resumes.
- Stage 8.1 recovered the stale scheduler row without manual edits: the new run started at 23:46:26 UTC, wrote a `no_trade` audit evaluating 2 of 19 eligible pairs, and finalized the job at 23:52:24 UTC with `last_state=no_trade`, `last_error=NULL`; the shared lease was later released/expired. This verifies one stale-row recovery path, not a full restart/load acceptance test.
- Stage 8.3 liveness/readiness routes merged in `0b131ec` and are deployed; main CI passed (Ruff + pytest). Render still has an empty service `healthCheckPath`, and the read-only Render connector cannot change this setting. Keep `/api/v1/health` as the Render liveness path; `/api/v1/ready` is the separate DB-aware probe.
- Post-Stage-8.2 timeout logs had no QueuePool matches in the inspected window, but the observation period was short; no claim of full resolution.

### Stage 9.2 execution update — 2026-12-06 01:35 UTC

- **Stage 9.1 concurrency control complete:** PR #38 merged as `4a4ce629943f73d344332da227709a69e7d02de8`; PR and post-merge main CI both passed (Ruff + pytest). Render deployment `dep-dcabj0c0916s73dga5mg` is Live. Market-wide readiness now uses `MARKET_DATA_API_READINESS_CONCURRENCY=1` by default rather than opening four pair scans against the shared three-connection pool.
- **Stage 9 production snapshot:** 43 pairs held candle records; 19 met the minimum history counts. At 01:24 UTC, 6/19 met the existing 6-minute 1m freshness threshold, and 13/19 remained stale. 24/43 remained history-short. The feed resumed after the Render process woke; freshness is improving but the complete universe is not yet ready.
- **Stage 8.1:** One stale-row recovery completed correctly at 23:52 UTC (`no_trade`, error cleared, lease released). A subsequent scheduler pass started at 01:22:49 UTC and was still running during the 01:26 deployment drain. Do not mark the scheduler acceptance complete until this pass finalizes and a second post-restart recovery is observed.
- **GitHub Actions scheduling:** The `Crypto paper scheduler` workflow is still `active`, but only five `schedule` runs were returned for Dec 4–6; the latest started 21:37 UTC and completed successfully after about 11m43s. Its output contained Gemini primary HTTP 429 errors with fallback-model use and no paper fills. This is inconsistent with the configured five-minute cron, but does not prove a billing/quota cause; schedule delivery/runner usage needs separate investigation.
- **Render sleep evidence:** The service is on the Free plan. One idle process was shut down at 23:54 UTC and the next started at 01:22 UTC; the missing 1m candles during that interval caused real stale-data rejections. Treat free-plan idle sleeping as a likely cause, not a proven diagnosis. Do not weaken the data-age gate.

### Stage 9.2 and backfill acceptance — 2026-12-06 01:36 UTC

- **Stage 9.2 code complete and deployed:** PR #39 merged as `9aac08be413b9682520bdd9fdebf250136a329b2`; PR CI and post-merge main CI both passed (Ruff + 338 pytest tests). Render deployment `dep-dcabmm4ec2ms73a9i8b0` is Live. The market-wide readiness response keeps its original `status` and `eligible_for_walk_forward` fields and now includes `readiness_code` (`READY`, `PENDING_DATA`, `STALE_DATA`, `DATA_GAP`) plus latest close timestamps/ages for 1m, 5m, 15m. Future close timestamps on any timeframe fail closed. Existing freshness and strategy gates are unchanged.
- **Stage 9.1 production observation at 01:36 UTC:** 43 pairs with candle history; 19 meet all three minimum history counts; among those, 6 have a fresh 1m candle (open-age <= 6 minutes, equivalent to the app's latest-close age <= 5 minutes), and 13 remain stale. 24 pairs remain history-short. This is partial recovery only; no pair is declared strategy-ready merely from these aggregate counts.
- **Stage 9.3 fairness implementation review:** Backfill task order preserves Bitbank scanner rank, interleaves 1m/5m/15m for each day, persists one scheduler checkpoint per pair/day/timeframe, skips completed tasks only when the exact candle timestamps are still present, and sorts never-attempted work ahead of retry work. Existing test `test_never_attempted_tasks_are_not_starved_by_repeated_failures` passes. Production logs also show duplicate-only daily tasks marked complete only after exact persisted timestamp verification (e.g., sol_jpy 1m 1,440/1,440, 5m 288/288, 15m 96/96; doge_jpy same counts), with zero accepted inserts and zero rejected candles. Treat duplicate-only as verified already-present coverage, not fresh ingestion.
- **Stage 9.3 acceptance remains open:** Long-run fairness across the full 43-pair universe and visible per-pair progress are not yet verified. Per-cycle task budget is 12 and interval is 300 seconds, so the backfill is intentionally incremental; monitor for any pair remaining permanently history-short.
- **Stage 8.1 recovery check at 01:36 UTC:** `autonomous-paper-entry` still showed `running` from 01:22:49 UTC with no new audit/completion and no active worker lease. The configured stale timeout is 15 minutes, so the next scheduler cycle should reclaim after 01:37:49 UTC. Recheck that it either completes with a new audit or records an explicit failure; do not hand-edit scheduler or ledger rows.
- **Render health-check setting:** Render service remains Live but `healthCheckPath` is empty. The deployed liveness endpoint is `/api/v1/health`; DB-aware `/api/v1/ready` is separate. The available Render connection is read-only for this service setting, so configure `/api/v1/health` in the Render Dashboard and verify it manually.
- **GitHub schedule and security blockers remain:** The five-minute `Crypto paper scheduler` workflow is enabled, but only five scheduled runs were returned in the inspected Dec 4–6 window; the latest completed successfully with Gemini primary 429/fallback and no paper fills. Branch protection remains off and secret-scanning state is not confirmed. Stage 7.1 is still open; never run the all-refs history rewrite without a separate explicit informed authorization.

### Stage 9.3 stale-only backfill efficiency fix — implementation pending CI

- Live candle coverage showed the recent-candle refresh worker already handles newest 1m/5m/15m bars, while the historical backfill worker and GitHub one-shot runner used full selector readiness (`eligible_for_walk_forward`) to decide whether to schedule nine old UTC days.
- A pair with complete/continuous history but only a stale latest 1m candle therefore consumed old-day task budget, even though fetching previous dates cannot make the latest candle fresher.
- A shared `requires_historical_backfill(readiness)` policy now excludes only freshness/future-latest-candle blockers (1m stale/future and 5m/15m future). It still schedules work for insufficient counts, gaps, invalid OHLC/closed bars and other historical-data blockers. Strategy eligibility remains based on the full, unchanged readiness gate.
- The same filter is wired into the Render historical backfill worker and GitHub Actions runner. Tests cover stale-only, all three timeframe future-close blockers, empty reasons, and stale-plus-missing/gapped/invalid history.
- Do not merge/deploy until both PR and main CI pass; then verify stale-only pairs stop appearing in historical task logs while recent-candle refresh continues to update them.

### Stage 8.1 scheduled-tick shutdown fix — implementation pending CI

- Production evidence: the autonomous paper-entry job was reclaimed after its 15-minute stale timeout at 01:53:10 UTC, but the Render deploy at 01:54:49 UTC restarted the process while the scheduled tick was still running. The old row remained `running` and its lease expired later; no new decision audit had been written by 01:57 UTC.
- The previous shutdown fix handled the detached manual `run-now` task, but the long-lived `run_forever` loop awaited its scheduled tick inline. Render's shutdown window could end before that tick completed, leaving an orphaned running row.
- The new change tracks the active scheduled tick as a child task. On lifespan shutdown, it cancels and awaits the tick; the existing cancellation handler writes `interrupted`, and the lease-finally block releases the shared worker lease. The loop catches this expected cancellation only when shutdown is in progress.
- Add an integration test proving a scheduled (not manual) auto-entry is persisted as `interrupted`, releases the lease, and exits cleanly.
- Do not merge/deploy until CI passes; verify the next restart leaves no orphaned `running` row and that the next scheduled tick can reclaim `interrupted` immediately.

### Stage 10.2 provider diagnostics — implementation pending CI

- The live scheduled paper run at 2026-12-05 21:37 UTC showed Gemini primary HTTP 429 followed by same-provider Lite fallback; the cycle completed without a paper fill. Render preflight confirms Gemini and OpenRouter credentials configured, while Groq is not configured there.
- Existing main already has multi-provider order Gemini -> optional Groq -> OpenRouter and pair-level failure handling. The new change adds safe structured Gemini quota category/ID/metric/value/model/location and retry-delay metadata without persisting provider messages, response bodies, prompts or credentials.
- OpenAI-compatible fallback parsing accepts both string content and text-part arrays, and records bounded shape/finish-reason/validation codes when a provider returns malformed structured output.
- Provider order, configured models, risk gates, trade cadence, cash, paper-only mode and live-order permissions are unchanged. CI must pass before merge/deploy.

### Stage 7.1 non-destructive secret-history audit — PR checks clean, scheduled full-history scan pending

- Gitleaks PR checks passed with **zero findings** on the PR diff under the default rules. The merged workflow checks out full history (`fetch-depth: 0`) and schedules an hourly/manual full-history scan over fetched reachable refs; the first scheduled full-history run has not yet been observed.
- A clean PR-diff scan is not proof that no credential was ever exposed and is not confirmation that GitHub's native secret scanning is enabled. Repository metadata/branch-protection endpoints did not expose definitive branch-protection or native secret-scanning state to the available integration.
- If any full-history scan finds a credential, review only redacted rule/file/commit metadata first, determine whether the credential is live, and rotate/revoke it before considering history cleanup.
- The existing all-refs history-rewrite workflow remains manual and must not be run without separate informed authorization because it force-pushes every branch and tag.

### Stage 9.4 dashboard data-readiness view — implementation pending CI

- Add a plain-English **Market Data Health** panel in the Overview category with READY / Need more history / Latest candle is old / Missing candles counts, per-pair 1m/5m/15m ages, history counts and simplified blocker reasons.
- The panel calls the existing read-only `/api/v1/market-data/readiness/market-wide` endpoint only when the user presses **Check data**. It is deliberately excluded from the 30-second dashboard auto-refresh because the endpoint inspects the full scanner-eligible universe and uses bounded database concurrency.
- No strategy, risk, data-quality or trade gates are changed. READY remains a data-quality result, not a buy signal.

### Stage 8.4 event-loop CPU isolation — implementation pending CI

- Production scheduler observations showed a paper-entry job retaining `running` state while the three-minute worker lease expired and another instance acquired it. Candle refresh also stopped progressing during the long selection window. This is consistent with synchronous CPU-heavy strategy/walk-forward evaluation blocking the asyncio event loop and starving the lease heartbeat; the evidence is suggestive, not a proven CPU profile.
- Move synchronous `StrategyResearchEngine.evaluate` and `WalkForwardSelectionEngine.evaluate_pair` into `asyncio.to_thread`. Database reads and exchange requests remain async; the walk-forward semaphore still limits concurrent pair evaluations to two.
- Add event-loop responsiveness tests proving a scheduled coroutine can run while each CPU-bound engine evaluates. No strategy thresholds, fees, slippage, risk limits, trade frequency, or live-order permissions change.
- After deploy, verify the lease renews every minute throughout a full paper-entry cycle, candle refresh continues while the selector runs, and the job writes a final audit/error instead of remaining `running`.

### Stage 9.5 recent-candle refresh throughput — implementation pending CI

- After the event-loop offload deploy, the 43-pair refresh universe showed only a small subset fresh at a time while the worker processed one pair at a time. The configured 24-hour lookback also re-checked/re-ingested a large duplicate window on every 60-second cycle.
- Reduce the recent refresh ingestion window from 24 hours to 4 hours. The 9-day historical backfill worker remains responsible for older missing history; the recent worker only needs enough overlap to keep current 1m/5m/15m bars fresh.
- Increase recent refresh pair concurrency from 1 to 2. The Bitbank client's global 300ms request spacing and max-four request semaphore remain unchanged; two pair workers can overlap network latency while limiting simultaneous DB ingestion to two, leaving capacity for the scheduler and backfill checks.
- Add startup preflight logging for the selected lookback and concurrency. Keep backfill readiness concurrency and market-wide readiness concurrency at 1.
- After deploy, observe the complete 43-pair refresh cycle duration, per-pair latest 1m ages, Supavisor pool timeouts and backfill completion. Revert concurrency to 1 if pool errors increase; do not weaken the 5-minute freshness gate.

### Important interpretation
The project has substantial modules (market ingestion, scanner, indicators, microstructure, news, Gemini analysis, Python strategy validation, walk-forward research, risk engine, paper ledger/execution, scheduler, shadow tracking, dashboard). However, feature presence and unit tests do not prove that the full production pipeline is reliable. No paper fills had been recorded in the inspected snapshot, so paper-forward performance was not yet established.

## 3. Roadmap and execution order

Do these stages in order. Each stage must have evidence and an acceptance check before moving on. Do not add new strategies or relax gates as a shortcut.

### Stage 7 — Security and release integrity (P0)
**Work**
1. Inspect Git history and all branches for committed credentials; verify the manual cleanup workflow run if history rewriting is required.
2. Revoke/rotate any credential that may have been exposed; never print secret values in logs or chat.
3. Verify dashboard first-time setup token enforcement on a fresh/empty setup path.
4. Confirm dashboard authentication, session/cookie protections, rate limits, and sensitive endpoint access.
5. Confirm Bitbank key is Read Only (`参照`) and has no order/withdrawal permissions.
6. Add/verify GitHub secret scanning and dependency/security checks; protect the main release path.

**Acceptance**
- No unresolved credential exposure; potentially exposed credentials rotated.
- Fresh dashboard bootstrap is protected and tested.
- Sensitive routes require authentication; secrets never appear in logs/client payloads.
- Security checks pass.

### Stage 8 — Runtime, scheduler, and database reliability (P0)
**Work**
1. Reproduce and diagnose the stale `running` scheduler job after process restart.
2. Verify lease renewal, ownership, recovery, idempotency, and completion/failure finalization.
3. Diagnose QueuePool timeouts under simultaneous dashboard, scheduler, candle backfill, and WebSocket writes.
4. Measure Render-to-Supabase latency; decide whether region alignment is worthwhile based on measurements.
5. Add/verify health/readiness endpoints and Render health checks.
6. Introduce versioned database migrations instead of relying only on runtime table creation.
7. Document and test backup/restore.
8. Account for Free-plan sleeping and scheduled-runner limitations; do not promise guaranteed 24/7 operation on a sleeping service.

**Acceptance**
- Restart/recovery integration tests pass.
- Scheduler never silently leaves an unrecoverable running job.
- No recurring DB pool timeout in a representative load test.
- Health checks and backup restore are verified.

### Stage 9 — Market-data readiness engine (P0)
**Work**
1. Build a per-pair, per-timeframe readiness matrix for 1m/5m/15m.
2. Validate candle count, timestamp continuity/gaps, closed-candle status, overlap, future timestamps, and latest-candle age.
3. Prioritize incremental backfill fairly across all supported pairs; bound concurrency and DB writes.
4. Distinguish `PENDING_DATA`, `STALE_DATA`, `DATA_GAP`, and `READY`; do not label missing data as a strategy rejection.
5. Expose last update, missing timeframe, candle coverage, and freshness in API/dashboard.
6. Test that readiness is deterministic and that incomplete data cannot reach strategy evaluation.

**Acceptance**
- Every pair has an explicit readiness state and reason.
- Only pairs meeting complete history and freshness rules enter analysis.
- Backfill does not starve live ticker/dashboard/scheduler DB activity.

### Stage 10 — Bitbank private account integration (P1)
**Work**
1. Verify authenticated private REST calls with a real Read-Only key stored only in Render secrets.
2. Test nonce uniqueness/monotonicity under concurrency, HMAC signing, timeouts, rate limits, and invalid credentials.
3. Return account balances through an authenticated backend endpoint only; never expose API credentials to browser code.
4. Show free/locked/total balances and approximate JPY valuation with a clear data timestamp.
5. Keep real exchange balances separate from the ¥100,000 paper ledger.
6. Make stale/unavailable account data visibly stale/unavailable, never silently present old balances as live.

**Acceptance**
- Successful read-only account smoke test.
- No trade/withdraw capability in this integration.
- Browser and logs contain no credentials.
- Real account and paper account are visibly and technically separate.

### Stage 11 — Decision intelligence dashboard (P1)
**Work**
1. Show each coin's decision path: data → Gemini → Python → walk-forward → microstructure → risk → paper execution.
2. Use plain-language statuses and explain each rejection reason.
3. Separate data failures from AI, strategy, walk-forward, and portfolio-risk rejections.
4. Show scheduler heartbeat, current cycle, last start/completion/success, and last error.
5. Show AI provider availability, fallback used, news-source health, and timestamps.
6. Separate real account balances, paper cash/equity/P&L, open paper positions, and hypothetical shadow outcomes.
7. Keep the existing five dashboard categories (Overview, Trading, Decisions, Research, System) coherent and mobile-friendly.

**Acceptance**
- Any audited coin can be traced to its exact decision stage and human-readable reason.
- No stale, shadow, or real-account data is mislabeled as current paper performance.

### Stage 12 — End-to-end paper execution validation (P1)
**Work**
1. Test the complete path: scanner → Gemini context → Python strategy → walk-forward qualification → risk → simulated execution → ledger.
2. Validate BUY/SELL lifecycle, fee/slippage/spread assumptions, persisted stop-loss/take-profit/trailing-stop, and position manager.
3. Test duplicate requests, idempotency, restart recovery, partial fills, rejected orders, and ledger reconciliation.
4. Accumulate genuine paper-forward observations. Do not force a trade if no candidate passes all gates.
5. Verify realized P&L against fills and fee-inclusive ledger accounting.

**Acceptance**
- At least one genuinely eligible candidate can traverse the complete path when market conditions allow; otherwise record why no candidate qualified.
- Paper fills, positions, exits, and ledger reconcile.
- No synthetic/manual trades used as evidence.

### Stage 13 — Strategy research and performance validation (P2)
**Work**
1. Evaluate all existing strategy families with consistent walk-forward methodology.
2. Report out-of-sample returns, drawdown, profit factor, trade count, win/loss distribution, and sample-size limitations.
3. Resolve the 48 shadow candidates at 1h/4h/24h horizons as their target times pass; label hypothetical outcomes clearly.
4. Analyze false positives, missed opportunities, regime sensitivity, and cost assumptions.
5. Stress-test fees, spread, slippage, and volatility.
6. Require documented evidence before promoting a strategy or changing thresholds.

**Acceptance**
- Strategy reports distinguish in-sample, out-of-sample, and paper-forward results.
- No strategy is promoted based on tiny samples or backtest-only gains.

### Stage 14 — Production operations and capacity (P2)
**Work**
1. Review growth of `market_events` and design retention/partitioning based on measured volume and query needs.
2. Monitor DB indexes, query latency, pool saturation, API quotas, and AI-provider costs.
3. Add structured logs, actionable alerts, incident/runbook documentation, and rollback procedures.
4. Perform a backup restore drill and deployment rollback test.
5. Decide whether always-on worker/hosting is needed for continuous position management.

**Acceptance**
- Monitoring and alerts are actionable.
- Backup restore and rollback are demonstrated.
- Capacity limits and uptime guarantees are documented honestly.

## 4. Immediate next execution backlog

Start here, not with new features:
1. **Stage 7.1 (still open):** Resolve branch protection/required checks, verify secret-scanning state, inspect exposure/rotation evidence, and verify Bitbank key permission mode. Do not execute the destructive history rewrite without separate explicit authorization.
2. **Stage 7.2 (complete):** Dashboard first-time setup token enforcement merged/deployed in `a718df2`; do not re-open setup or reset production credentials.
3. **Stage 8.1 (in progress):** Manual run-now shutdown is guarded, but a scheduled tick was still orphaned during a Render deploy. Track/cancel the active scheduled tick on shutdown, persist `interrupted`, release its lease, then verify a subsequent tick recovers without hand-editing scheduler state.
4. **Stage 8.2 (deployed, observation open):** Reduced candle-history reads and background concurrency are deployed in `5bc1074`; observe pool timeouts/query latency over a longer normal-use window.
5. **Stage 8.3 (deployed, setting open):** Liveness `/api/v1/health` and DB readiness `/api/v1/ready` are deployed in `0b131ec`; set Render service healthCheckPath to `/api/v1/health` in the dashboard, then verify it.
6. **Stage 9.1 (deployed, data acceptance open):** Bounded market-wide readiness concurrency deployed in `4a4ce62`; monitor 43-pair history/freshness after Render idle windows. Keep stale-data gates closed.
6a. **Stage 9.5 (in progress):** Shorten recent-candle ingestion to a 4-hour rolling window and raise pair concurrency from 1 to 2; validate full-universe freshness and DB pool health before acceptance.
7. **Stage 9.2 (complete):** Explicit per-pair readiness codes and 1m/5m/15m latest timestamps/ages deployed in `9aac08b`; existing API fields and safety gates are preserved.
7a. **Stage 9.4 (in progress):** Surface the readiness matrix in the dashboard with a manual, read-only check; keep it out of automatic 30-second polling to protect the database pool.
8. **Stage 9.3 (in progress):** Exact persisted-timestamp verification, completed-task revalidation, and new-work-before-retry fairness are covered by tests. A new shared filter prevents freshness-only blockers from consuming old-day backfill budget; merge/deploy and verify it in Render logs before acceptance. Continue monitoring full-universe progress and starvation.
9. **Stage 10.1:** Verify Bitbank Read-Only account API using Render-stored credentials; never request secrets in chat.
10. Then build decision visibility and genuine paper lifecycle evidence.

## 5. Rules for future ChatGPT sessions

When the user starts a new chat and says **"Crypto project continue"**, **"Next stage"**, or similar:

1. Read this file first: `docs/ROADMAP_NEXT_STAGES_AND_HANDOFF.md`.
2. Inspect the latest GitHub commit, relevant source/tests, latest CI runs, latest Render deployment/logs, and current Supabase scheduler/data/ledger state. Do not assume this snapshot is still current.
3. Identify the first incomplete acceptance criterion in the roadmap and continue from there.
4. Make actual code changes and tests when tool access allows; do not merely repeat the plan.
5. Before claiming completion, verify the commit, CI result, Render deployment, and relevant production DB/log evidence.
6. If user action is required (e.g., adding a secret in Render), explain exactly what to do and never ask them to paste credentials into chat.
7. Keep trading paper-only and all risk/data-quality gates intact.

**Safe operating rule:** Never enable live trading, place real orders, or enable withdrawals. Any future live-trading proposal requires a separate, explicit user decision and independent safety review.


## Execution update — 2026-12-06 05:44 UTC

This section supersedes earlier snapshot statements above where newer live evidence is available.

### Completed since the original 2026-12-05 audit
- Dashboard polish PR #57 merged to `main` as `6e20cccbefc841c96b3fffe5adb0b6310e2d5b33`. Post-merge CI passed (Ruff + pytest), and Render deployment `dep-dcaf3b49v7es73fo6d20` is Live. Dashboard category navigation, copy, accessibility, Tailwind initialization, and UI regression coverage are complete.
- Render service health check is now configured to `/api/v1/health`; the service configuration was re-read on 2026-12-06 and confirms this path.
- Stage 8.1 scheduled-tick shutdown handling is present in `paper/scheduler.py`: the scheduled tick is tracked as a child task, cancellation persists an interrupted state, and the shared lease is released. Production acceptance is still open (see below).
- Stage 8.4 CPU-heavy strategy and walk-forward evaluation is isolated from the event loop in the current mainline code.
- Stage 9.3 stale-only historical backfill filtering is present in the deployed worker; it prevents freshness-only blockers from consuming old-history backfill task budget. Full 43-pair fairness acceptance remains open.
- Stage 9.4 Market Data Health panel and Stage 9.5 recent-candle refresh improvements are in the deployed dashboard/worker code. The recent refresh now prioritizes freshness and operates with a four-hour window and pair concurrency two; do not loosen the freshness gate.
- Stage 10.2 safe provider diagnostics are present in mainline; provider order and safety gates remain unchanged.

### Latest production evidence — 2026-12-06 05:44 UTC
- Render service `srv-dc992o7lk1mc73e6o2og` is Live on the Free plan, auto-deploys from `main`, uses one Virginia instance, and has healthCheckPath `/api/v1/health`. Free-plan sleeping remains a continuity limitation; do not promise guaranteed 24/7 monitoring.
- A bounded 8-day candle query still finds 43 pairs with records, but only 19/43 meet the minimum history-count thresholds (9,600 1m / 1,920 5m / 640 15m). The remaining 24 are history-short. In the sampled rows, latest 1m bars were about 167 seconds old, while 5m bars were about 347–947 seconds old and 15m bars about 1,547 seconds old. Treat this as partial coverage, not full-universe readiness.
- `autonomous-paper-entry` was observed in `running` state from 05:34:42 UTC, with last completion/success at 04:47:28 UTC and latest decision audit at 04:34:37 UTC. The shared paper-position-manager lease continued renewing (through 05:44:55 UTC at the latest check), so the worker appears active rather than abandoned. Recheck after the cycle/lease; do not manually edit scheduler rows or leases.
- At the same snapshot, the paper ledger had 0 orders, 0 fills, and 0 open positions. Shadow tracking had 98 records, 0 fully resolved. Do not claim paper profitability or completed end-to-end execution proof.
- The queried Render warning/error log window 05:20–05:43 UTC returned no entries. This is a short observation only, not proof that pool saturation is permanently resolved.
- Supabase advisor returned no warning-level security/performance/health issues in the latest check.

### Current Stage status and blockers
- **Stage 7.1 — Security/release integrity: OPEN.** GitGuardian's PR check on the current Stage 10 branch reported no secrets in the four commits it scanned. This is not a full reachable-history clearance. The scheduled/full-history secret audit still needs a successful full-history run verified. The repository's `main` branch is not protected and required checks are not enforced; the connected GitHub integration cannot change administration-level protection settings. Configure a branch ruleset/branch protection in GitHub repository Settings, requiring CI and secret checks before merge. Native secret-scanning state is not confirmed. Bitbank key permission mode (Read Only / `参照`, with no trade/withdraw scopes) has not been independently verified. Do not run the destructive all-refs history rewrite without a separate informed authorization.
- **Stage 7.2 — Dashboard bootstrap token: COMPLETE.** Do not reset production credentials or reopen first-time setup.
- **Stage 8.1 — Scheduler restart acceptance: CODE COMPLETE, PRODUCTION ACCEPTANCE OPEN.** The current scheduled run is long-lived but has a renewing lease. Verify that it eventually finalizes an audit/state and that a subsequent process restart does not leave an orphaned `running` row.
- **Stage 8.2 — DB pool/load: OBSERVATION OPEN.** The short latest log window is clean; continue observing normal dashboard + refresh + scheduler load. Do not increase DB concurrency without measured evidence.
- **Stage 8.3 — Health endpoints/Render health check: COMPLETE.** Render now points to `/api/v1/health`; DB-aware `/api/v1/ready` remains separate.
- **Stage 9 — Market-data readiness: IMPLEMENTATION MOSTLY COMPLETE, DATA ACCEPTANCE OPEN.** Per-pair readiness codes and the manual dashboard matrix are deployed. 24/43 pairs remain short of full history in the latest bounded snapshot. Only pairs passing the full per-timeframe history, gap, closed-bar, overlap, and freshness checks may enter strategy evaluation.
- **Stage 10 — Bitbank account: IN PROGRESS.** The backend read-only private endpoint exists. PR #58 adds a separate real-account dashboard panel, authenticated manual refresh, stale/error states, best-effort public JPY marks, and monotonic unique private API nonces under concurrency. CI is pending for the latest PR head `71ed0be623a77eb6e2fc326eb2f68d2eb43303c7`. After merge/deploy, a successful authenticated production smoke test still requires the user's dashboard login and valid Bitbank credentials stored only in Render. Confirm Read Only permission in Bitbank settings; never paste credentials into chat.
- **Stage 11 — Decision intelligence dashboard: BASE UI COMPLETE.** Five categories and decision/research explanations are deployed. The Stage 10 real-account panel is tracked separately and must not be mixed into paper metrics.
- **Stage 12 — End-to-end paper proof: OPEN.** No real paper orders/fills/positions exist yet. Accumulate genuine eligible cycles and validate order/fill/exit/fee/ledger reconciliation; never force trades or insert synthetic ledger rows.
- **Stage 13 — Strategy research: OPEN.** Resolve shadow horizons as their target times pass (98 pending at the latest snapshot), report out-of-sample and paper-forward evidence separately, and do not promote strategies on tiny samples.
- **Stage 14 — Operations/capacity: OPEN.** Retention/partitioning, actionable alerts, verified backup restore, rollback drill, and honest uptime/capacity limits remain to be demonstrated.

### Next execution order
1. Finish PR #58 CI; fix any test/lint failures, merge only after all checks pass, then verify Render deployment and the authenticated read-only account path.
2. Recheck the current scheduler run, lease renewal, decision audit, and post-restart recovery; collect a longer DB pool observation window.
3. Continue 43-pair backfill fairness and per-pair history readiness until the full matrix is explicitly measured. Never bypass freshness/history blockers.
4. Complete Stage 7.1 only through non-destructive scans, documented credential rotation if indicated, and user-configured branch protection/Bitbank permission verification. Do not rewrite history without explicit authorization.
5. Begin Stage 12 genuine paper lifecycle proof; then Stage 13 research and Stage 14 operations.



## Live execution update — 2026-12-06 05:52 UTC

This is the newest operational snapshot. It supersedes the earlier 05:44 UTC Stage 10 pending note above.

### Stage 10 — Bitbank read-only account UI: CODE MERGED
- PR #58 merged as `a3037b5f7ddca83e759ceb7586a1f4d49828a2b7`: authenticated manual refresh, distinct actual-account panel, free/locked/total balances, best-effort public JPY marks, and monotonic unique private API nonces.
- PR #59 merged as `e276a9e6379089fe61b70a8aae163be4347aa833`: preserves the Paper Account Summary in Overview and places the real Bitbank account panel in Trading.
- PR #60 merged as `9e3f02b2ecd7d3f65836ebb54e49491b40a68df0`: adds a direct Bitbank Account link to the Trading sidebar.
- PR CI passed for all three changes. Main CI passed after PR #58 and #59; CI for #60 is still running at this snapshot. Render deployment for #59 was Live; deployment for #60 had a successful build and was rolling out.
- The Bitbank private key and secret environment-variable names are present in Render, but their values are intentionally not read. The authenticated production `/api/v1/bitbank/account/assets` smoke test has not yet been observed in logs. User must use the dashboard's Trading → Bitbank Account → Refresh account action after the latest deployment and verify the Bitbank API key has Read Only (`参照`) permission. Never ask for or paste the secret values.

### Stage 9 — updated market-data acceptance
- After the current candle refresh, a deduplicated 8-day query found 43 pairs, all 43 fresh within the sampled 1m/5m/15m freshness limits.
- 25/43 pairs now meet the minimum history-count thresholds (9,600 1m / 1,920 5m / 640 15m); 18/43 remain history-short. Do not describe the entire universe as ready.
- The historical backfill queue contains 707 completed tasks with 0 recorded errors.
- Render's latest startup preflight confirms `MARKET_DATA_CANDLE_REFRESH_PAIR_CONCURRENCY=2`. The preceding instance had been running at 4; the environment variable was safely changed to 2 without replacing other variables, and the next deploy applied it.
- The new instance completed its 43-pair 1m refresh with 0 request failures; the next 5m/15m refresh phase started with pair concurrency 2.

### Stage 8 — scheduler and DB operations
- The 05:34:42 UTC autonomous paper-entry run completed at 05:43:56 UTC as `no_trade`, with 20 eligible pairs evaluated and no recorded error. The shared lease was released.
- After the subsequent Render process restart, the application returned health 200 and acquired a new paper-position-manager lease; the persisted auto-entry job remained in a completed `no_trade` state rather than being stranded as `running`. This is positive restart evidence, but repeat across additional deploys before closing the acceptance item.
- Render application logs from 05:20–05:50 UTC contained no warning/error entries. This remains a limited observation window, not a long-run pool saturation proof.
- Supabase advisor still reports no warning-level security/performance/health issues. Versioned migration history currently lists only two migrations; much of the schema is still created by application startup. Stage 8.2 migration/pool hardening remains open.

### Stage 13 — latest shadow sample and report
- Added `docs/PHASE_6_31_SHADOW_OUTCOME_RESEARCH_SNAPSHOT.md`.
- 118 shadow outcomes: 1h 98 resolved / 20 pending; 4h 50 resolved / 68 pending; 24h 0 resolved / 118 pending.
- 1h resolved sample: 24 wins / 74 losses; mean -45.03 bps; median -57.60 bps.
- 4h resolved sample: 13 wins / 37 losses; mean -204.12 bps; median -111.62 bps.
- By blocked stage, the resolved averages remain negative in the current small sample. This is rejected-signal shadow data, not actual strategy P&L and not a basis for weakening entry/risk gates.

### Additional live observations
- Latest autonomous audit used Gemini fallback model `gemini-3.5-flash-lite` after primary Gemini HTTP 429 responses; OpenRouter is configured, Groq is not configured. The fallback path produced assessments, but primary quota remains a reliability issue to monitor.
- `market_events` is approximately 319 MB total (188 MB heap + 131 MB indexes), with about 560,161 estimated rows. Retention/partitioning and query-plan work are important before this grows further.
- Current paper ledger remains at 0 orders, 0 fills, and 0 open positions. The bot has not demonstrated a genuine end-to-end fill/exit yet.

### Remaining gates before calling the whole project complete
1. Complete the authenticated Bitbank read-only account refresh smoke test and verify exchange key permission mode in Bitbank settings.
2. Continue 43-pair backfill until history, gap, overlap, and freshness requirements are met for the desired universe; currently 18 pairs remain history-short.
3. Observe several more scheduler cycles/restarts and longer DB pool behavior; do not manually edit leases or force trades.
4. Finish Stage 7.1: a successful full reachable-history secret scan, native GitHub secret-scanning state, and main-branch ruleset/required checks remain unverified. PR diff scans passing is not a substitute for a full-history scan. The GitHub integration cannot change administration-level branch protection settings.
5. Finish Stage 8.2 with versioned schema migration strategy, load/pool measurements, and controlled connection budgets.
6. Finish Stage 12 with genuine paper-only order/fill/exit and ledger reconciliation when a real signal passes every existing gate. No synthetic production trades.
7. Finish Stage 13 after 24h shadow horizons mature and sufficient out-of-sample/forward evidence accumulates.
8. Finish Stage 14 with verified backup/restore, retention/partitioning, alerts, rollback drill, and capacity/uptime plan. Render is on the Free plan and may sleep; do not claim guaranteed 24/7 service.

## Live execution update — 2026-12-06 06:43 UTC

This update supersedes the earlier operational snapshots above for the changes listed here. Production acceptance is deliberately separated from code merge/deployment.

### Stage 7 — Supabase backend-table grants: COMPLETE
- PR #63 (9007e958) revoked anon and authenticated table privileges from public.market_events.
- PR #65 (54a24998) extended the private-by-default grants policy to all 16 backend-owned tables: market events, news articles, paper accounts, credentials, decision audits, orders/fills/ledger/positions, scheduler jobs, shadow outcomes and worker leases.
- Production read-only verification: 16/16 tables have RLS enabled, 0/16 have any of the checked anon/authenticated SELECT/INSERT/UPDATE/DELETE grants, and the service role retains the SELECT privileges required by backend processing.
- RLS-enabled tables without client policies are intentional for these backend-only data stores. Do not add public policies without an explicit product requirement and security review.

### Stage 8.2 — DB/pool and load: OBSERVATION OPEN
- PR #61 (05248a7b) added the five missing paper-ledger FK indexes; Supabase Performance Advisor no longer reports the prior missing-FK-index warnings.
- The 06:36 UTC production Postgres log window recorded statement timeouts on:
  - The Render application's candle-history query over market_events (window-function revision ranking for a pair/timeframe).
  - Several Supabase postgres_exporter metrics queries against pg_stat_statements.
- The SQL tool also intermittently returned connection timeouts during this period. Supabase project status still returned ACTIVE_HEALTHY; this is not evidence that all SQL workloads were healthy.
- To reduce simultaneous market-data writes/refresh activity while investigating, the Render environment variable MARKET_DATA_CANDLE_REFRESH_PAIR_CONCURRENCY was changed from 2 to 1 (merged config change not required). The new Render deploy was still rolling at 06:43 UTC: the previous instance was returning health 200, and the new instance process had started but had not yet logged application startup complete. Re-check its startup preflight before accepting the change.
- Do not increase database or refresh concurrency until representative query latency and pool measurements are stable.

### Stage 8.3 — Supabase Cron backfill: CODE DEPLOYED, FIRST DELIVERY NOT VERIFIED
- PR #67 merged as 252b97e6; CI passed (Ruff + pytest) and Render deployment dep-dcag2qoae00c73e04br0 became Live at 06:33 UTC.
- The authenticated endpoint POST /api/v1/market-data/backfill/cycle accepts only the fixed {"source": "supabase-cron"} body with a five-minute timestamp window and HMAC-SHA256 signature. The raw BACKFILL_ADMIN_TOKEN is kept in Render and Supabase Vault; it is not sent as an HTTP header.
- The endpoint runs one bounded cycle (at most 12 persisted pair/date/timeframe tasks) and uses the shared task claims plus an in-process cycle lock. Local in-process backfill loop is disabled when the external Cron token is configured.
- Production Supabase migration 20261206063357_enable_supabase_cron_backfill_scheduler is applied. pg_cron 1.6.4, pg_net 0.20.4 and pgcrypto 1.3 are installed. Vault contains the two expected secret names (render_backfill_token and render_backfill_url); secret values were not read.
- Cron job 1, sanny-crypto-historical-backfill, is recorded active on */5 * * * *.
- The first observed run at 06:35 UTC failed with job startup timeout; there was no net._http_response row, so the signed HTTP endpoint has not yet been reached. No further start was present in the queried 06:39:30–06:42:30 Postgres log window.
- At the inspected snapshot, cron.use_background_workers=off, cron.host=localhost, and max_worker_processes=6; the pg_cron launcher process was present. Do not change these postmaster settings or restart production Postgres without first verifying the supported managed-project configuration path and the available background-worker capacity.
- Acceptance remains open until a scheduled invocation returns HTTP 200, Render logs show the authenticated endpoint call, and a bounded cycle summary plus persisted task changes are verified. Do not infer success from an active cron.job row alone.
- PR #68 merged as c12ffc5c to place the exact already-applied migration filename in Git. PR and post-merge main CI passed.

### Stage 9 — latest market-data coverage snapshot
- The most recent bounded 8-day query before the current DB timeout window found all 43 JPY pairs fresh across the 1m/5m/15m checks.
- 25/43 pairs met the minimum history counts (9,600 × 1m, 1,920 × 5m, 640 × 15m); 18/43 remain history-short. Continue backfill fairly across the active NORMAL pair universe, and keep all existing freshness/history gates unchanged.

### Stage 13 — strategy-attributed shadow outcomes
- PR #66 (8703c456) is merged and deployed. Newly evaluated Python-stage strategy rejections now create separately tagged shadow outcomes for each evaluated strategy candidate; existing untagged historical samples are not retroactively assigned a strategy.
- Verify new tagged rows after a genuine autonomous evaluation cycle. These are hypothetical markouts, not paper fills or realized strategy P&L.

### Current remaining acceptance gates
1. Complete the rolling Render deploy and confirm its startup preflight reports candle refresh pair concurrency 1; watch for continued Postgres statement timeouts.
2. Resolve the Supabase Cron job startup timeout with supported managed-Postgres configuration/host settings; do not change postmaster settings or reboot without a validated plan. Verify HMAC-signed HTTP delivery and persisted backfill task completion before closing Stage 8.3.
3. Continue the full 43-pair history backfill; 18 pairs are still below the minimum history counts in the latest verified snapshot.
4. Complete Bitbank private read-only account refresh using the dashboard's Trading → Bitbank Account → Refresh account action; independently verify API-key permissions are Read Only (参照). Never request secrets in chat.
5. Complete Stage 12 only with genuine signal-qualified paper orders/fills/exits and ledger reconciliation. Current paper-only constraints remain; no synthetic fills and no gate relaxation.
6. Continue Stage 13 horizon maturation and out-of-sample review; do not promote strategies from rejected-signal markouts or small samples.
7. Finish Stage 7.1 (full reachable-history scan, native secret-scanning/branch ruleset state and Bitbank permission verification) and Stage 14 (backup restore drill, monitoring/alerts, rollback, retention/partitioning and capacity plan).


## Live execution update — 2026-12-06 10:29 UTC

This update supersedes the earlier Stage 8.2/8.3 operational snapshots above where they conflict. Production acceptance remains separate from code merge/deployment.

### Stage 8.2 — database pool protection and candle-history indexing: IMPROVED, OBSERVATION OPEN
- PR #89 merged the Supavisor-safe shared pool configuration: one SQLAlchemy connection per process, no overflow, 90-second pool wait.
- Production later showed the actual starvation mechanism: a slow historical `SELECT DISTINCT ON` held the only app session long enough for Bitbank stream writes to hit QueuePool's 90-second timeout.
- PR #91 reduced readiness history reads to the existing exact thresholds (9,600 × 1m, 1,920 × 5m, 640 × 15m), kept reads sequential, and added per-timeframe timing logs.
- PR #94 added a 15-second PostgreSQL statement timeout to backfill-readiness reads only, using transaction-local `set_config(..., true)`. A timeout still fails closed; it cannot mark a pair ready or relax any trading gate.
- Created and verified `ix_market_events_pair_interval_closed_ts_v2` (72 MB; `indisvalid=true`, `indisready=true`). It is a partial B-tree index on pair, JSON timeframe, timestamp, received time and event ID, covering only closed candle rows.
- Actual PostgreSQL plans now use this index: 9,600 × 1m query 1.057 s; 1,920 × 5m query 195.7 ms; 640 × 15m query 66.1 ms. The 1m query plan showed an Index Scan, not a sequential table scan.
- A bounded production readiness batch after deployment loaded each timeframe in about 2.8–4.6 seconds, below the 15-second cap. The observed post-deploy Render error window had no warning/error entries.
- Keep long-run pool and query-latency observation open. Do not increase the SQLAlchemy pool beyond one session per process without a measured Supavisor capacity budget.

### Stage 8.3 — authenticated Supabase Cron backfill: DELIVERY VERIFIED, CYCLE RESTART RECOVERY OBSERVATION OPEN
- PR #93 extended the Market data backfill workflow path filters so relevant DB/backfill code changes trigger one bounded smoke cycle after deployment.
- PR #94 deployed successfully; the matching GitHub Actions smoke returned `status=accepted` for a bounded 12-task cycle, and its readiness scan completed for a rotating four-pair window.
- The Supabase Cron job `sanny-crypto-historical-backfill` (job 1, every five minutes) was re-enabled after the index became valid and the 15-second readiness timeout deployed.
- At 10:25 UTC, Cron recorded a successful `net.http_post` invocation and Render logged `trigger_source=supabase-cron`, confirming the HMAC-signed endpoint delivery path is working.
- That particular cycle was interrupted by the planned Render environment-variable deployment at 10:26 UTC. One task remains persisted as `running` (`candle-bf-mana-jpy-20261201-5min`); do not manually edit it. Let the existing stale-task timeout/reclaim logic retry it on a later cycle.
- At the latest inspected snapshot, scheduler task rows were 732 completed, 1 running, 0 failed. Re-check after the next scheduled cycles before closing the recovery observation.

### Stage 8.4 — Bitbank candle refresh throughput: IMPROVED, OBSERVATION OPEN
- The 43-pair 1m refresh previously took 253.5 seconds with `MARKET_DATA_CANDLE_REFRESH_PAIR_CONCURRENCY=1`.
- Changed the Render setting to 2 (within the app's validated 1–4 range); the new deployment is Live and startup preflight confirms `candle_refresh_pair_concurrency=2`.
- First 43-pair 1m phase at concurrency 2 completed in 121.5 seconds: 43 requests, 26,978 candles received, 10,277 selected, 10,277 duplicates, 0 accepted, 0 failures. The zero accepted count means the selected bars were already persisted; it is not a refresh failure.
- This is about a 52% reduction in observed phase duration, but it still exceeds the configured 60-second refresh interval. Measure the 5m/15m slow phase and additional cycles before considering any further concurrency change. The Bitbank client's shared REST limiter remains 0.30 seconds between request starts; do not bypass it.

### Current operational state and next checks
1. Main is at PR #94 merge commit `a68919d0f2104353af7f8945e315d77becbdf4eb`; CI, Ruff, pytest and security checks passed.
2. Render service is Live on that commit. Startup preflight confirms paper mode, `live_trading_enabled=False`, Gemini key configured, stream enabled, candle refresh enabled, pair concurrency 2, readiness concurrency 1.
3. Closed-candle index is valid/ready and being selected by PostgreSQL query plans.
4. Supabase Cron job 1 is active again. Verify at least two more scheduled cycles complete without deployment interruption and that persisted task rows return to zero running/failed after stale recovery.
5. Continue measuring the full 43-pair refresh cycle and keep an eye on Bitbank API failures and QueuePool timeouts.
6. Keep all trading gates unchanged. No live orders, synthetic fills, or forced paper trades are authorized by these infrastructure improvements.


### Follow-up observation — 2026-12-06 10:31 UTC
- The 10:30 UTC Supabase Cron run also recorded `net.http_post` success and Render accepted a second authenticated `trigger_source=supabase-cron` cycle (`max_tasks=12`). This confirms repeated scheduled delivery, not just a one-off request.
- The 10:25 cycle's interrupted task remains `running` pending stale-timeout reclaim; the 10:30 cycle has one task currently running. Latest task summary: 733 completed, 2 running, 0 failed. No manual task/lease edits were made.
- The first 1m refresh at pair concurrency 2 completed in 121.5 seconds versus 253.5 seconds at concurrency 1, with zero REST failures. The subsequent 5m/15m phase was still progressing at the latest observation; its final duration remains to be measured.
- Since the 10:26 deployment, the inspected Render warning/error log window remains empty.


## Live execution update — 2026-12-06 12:35 UTC

This is the latest production handoff and supersedes older operational snapshots above where they conflict.

### Stage 8.10 — bound historical candle coverage query: MERGED AND DEPLOYED
- PR #99 added a transaction-local PostgreSQL statement timeout (15 seconds by default) to the batched candle-coverage query used by resumable backfill.
- Added PostgreSQL query-contract and timeout-validation tests.
- GitHub CI, Ruff/pytest and GitGuardian checks passed. PR #99 merged to main.
- Render deploy dep-dcal8mm8bjmc739d4c60 reached Live; startup and /api/v1/health returned HTTP 200.
- Production evidence after deployment showed the existing 1m history query for sky_jpy was canceled by its 15-second statement timeout. This protects the connection from an unbounded query but exposes the need to isolate per-pair readiness failures and optimize the underlying 1m read.

### Stage 8.11 — isolate per-pair readiness query failures: MERGED AND DEPLOYED
- PR #102 catches SQLAlchemy errors returned by each readiness task in the rotating batch, logs the affected pair, and defers only that pair to a later cycle.
- Other candidates can continue through the same cycle; failed evidence is never interpreted as READY or used to create new backfill work.
- Added readiness_scan_failures to the cycle summary and a regression test proving a timeout on one pair does not abort valid candidates.
- GitHub CI, Ruff/pytest and GitGuardian checks passed. PR #102 merged to main at c51fcef12dd4f5030168b6ad3916df44bb395162.
- Render deploy dep-dcalb7oic9ks73fl71ag reached Live at 12:34:05 UTC. New instance completed startup; /api/v1/health returned HTTP 200; inspected post-deploy warning/error window was empty.
- A duplicate manual deploy attempt during this period failed once with Supavisor ECHECKOUTTIMEOUT (session-mode pool checkout after 15 seconds); the service recovered on the subsequent successful auto-deploy. Treat rolling-deploy connection pressure as an open reliability item.

### Production findings and current settings (12:35 UTC)
- Live trading remains disabled: TRADING_MODE=paper, LIVE_TRADING_ENABLED=false.
- Latest startup preflight reports MARKET_DATA_STREAM_ENABLED=true, but MARKET_DATA_CANDLE_REFRESH_ENABLED=false.
- Latest startup preflight reports PAPER_POSITION_SCHEDULER_ENABLED=true, but PAPER_POSITION_SCHEDULER_AUTOSTART=false. Do not silently change these Render environment settings; they may be intentional operator controls.
- Because both candle refresh and scheduler autostart are off, the historical backfill worker is not initialized. The authenticated /api/v1/market-data/backfill/cycle request returned HTTP 503 (worker unavailable) on the latest deploy. This is configuration-gated, not an authentication failure.
- Paper ledger snapshot: 0 orders, 0 fills, 0 positions. No live orders or synthetic fills were created.
- A 1m readiness query for sky_jpy hit the 15-second statement timeout. A prior database log sample showed 1m DISTINCT ON queries taking roughly 12–15 seconds despite using ix_market_events_pair_interval_closed_ts_v2. Underlying query latency remains unresolved.
- The API remains healthy, but do not claim full market-data/backfill readiness while the two operator-controlled background settings remain disabled.

### Next work — Stage 8.12
1. Diagnose why the 1m readiness query is slow despite the partial index; inspect actual row counts, duplicate revision volume, and query I/O without running heavy production scans.
2. Reduce row transfer/Python hydration cost for readiness inspection where possible, while preserving latest-revision selection, closed-candle filtering, exact 9,600/1,920/640 thresholds, gap/overlap/OHLC checks and fail-closed behavior.
3. Add bounded per-cycle database work and recovery tests so repeated query timeouts cannot starve the app pool or abort all candidates.
4. Keep production settings MARKET_DATA_CANDLE_REFRESH_ENABLED=false and PAPER_POSITION_SCHEDULER_AUTOSTART=false unchanged unless the operator explicitly asks to re-enable them.
5. After any code deployment, verify health, database pool behavior, scheduler/backfill availability, and paper ledger invariants. Keep live trading disabled.


## Live execution update — 2026-12-06 12:43 UTC

### Stage 8.12 — paginated historical candle readiness reads: MERGED AND DEPLOYED
- PR #104 merged to main as commit `33df82358fc1374ba1491fb04ed9f5977843608a`.
- Added timestamp-bounded, newest-first candle history pages with latest-revision selection and exclusive page cursors. Backtest/readiness history reads now request pages of at most 1,000 rows, release the DB connection between pages, retain the 15-second per-page PostgreSQL timeout, and stop at the requested history floor.
- Regression coverage includes non-overlapping SQLite pages, PostgreSQL cursor bounds, and paginated readiness loading/timeout behavior. PR CI passed: Ruff, pytest, GitGuardian and Git history security scan.
- Render deploy `dep-dcalfmbbc2fs73ekpmig` reached `live` at 12:42:22 UTC. New instance `srv-dc992o7lk1mc73e6o2og-nrnbt` completed startup and returned repeated `/api/v1/health` HTTP 200 responses. The previous instance shut down cleanly; no warning/error application logs were seen in the inspected 12:40–12:44 UTC window.
- Startup preflight still reports `TRADING_MODE=paper`, `LIVE_TRADING_ENABLED=false`, `MARKET_DATA_CANDLE_REFRESH_ENABLED=false`, and `PAPER_POSITION_SCHEDULER_AUTOSTART=false`. The authenticated backfill-cycle endpoint returned HTTP 503 because the worker is not initialized under these controls. Do not silently change them.

### Stage 8.13 — production query performance audit: IN PROGRESS
- Read-only database snapshot: `market_events` estimated 630,608 live rows, 1,714 dead rows, approximately 415 MB total (200 MB heap).
- The closed-candle partial index `ix_market_events_pair_interval_closed_ts_v2` is present (74 MB). A bounded EXPLAIN (without ANALYZE) for `sky_jpy`/1min selects this index and estimates 84 rows; a bounded source breakdown shows 15,106 stored rows and 15,105 distinct timestamps for that pair/timeframe, so planner cardinality is materially underestimated. This is a planner-statistics/estimation lead, not yet a proven root cause.
- `pg_stat_statements` shows 195 calls for the current `DISTINCT ON` candle-history query shape, about 8,197.7 ms mean execution time and 1,598,541.8 ms cumulative execution time (stats are cumulative and may include pre-deploy calls). Older batched readiness aggregation also has high observed latency; separate those query IDs from the ORM history-read query before attributing the bottleneck.
- The candle-history index has 142 scans / 801,523 tuples read / 780,457 heap tuples fetched in the inspected stats snapshot. The table had recent auto-analyze and autovacuum; dead tuples were low relative to live rows.
- Critical acceptance limitation: Stage 8.12 pagination has not yet been exercised by the production backfill/readiness worker because candle refresh is disabled and the worker is unavailable. Do not claim production latency improvement until a permitted, bounded worker run or an equivalent safe measurement is available.
- Next: compare bounded page query latency and buffer behavior when safely executable; investigate expression/extended statistics and estimate quality; inspect per-page timings and connection checkout/hold duration. Avoid full-table EXPLAIN ANALYZE, heavy scans, speculative indexes, schema changes, or concurrency increases without measured evidence.
- Preserve latest-revision ordering, closed-candle filter, timestamp-exclusive cursor semantics, exact 9,600/1,920/640 thresholds, and fail-closed readiness. Do not weaken any strategy/data/risk gate.

### Current production safety snapshot
- Render service is healthy; `/api/v1/health` returned HTTP 200 on the new instance.
- `TRADING_MODE=paper`; `LIVE_TRADING_ENABLED=false`.
- Candle refresh and paper scheduler autostart remain disabled as operator-controlled settings.
- Paper ledger was last verified at 0 orders, 0 fills and 0 positions in the 12:35 UTC snapshot; this was not re-queried during the 12:43 audit.


### Stage 8.13 — bounded pagination query experiment (12:52 UTC)
- Both Render deployments completed successfully: Stage 8.12 manual deploy `dep-dcalhflg1s2s73bhv3g0` Live at 12:47:24 UTC; roadmap-only commit `a4db620ff9267b378087393ee1f9d65d2cd7f84e` deployed as `dep-dcalhuoic9ks73flbj2g`, Live at 12:49:29 UTC. New instances completed startup; health checks returned HTTP 200.
- On production `sky_jpy`/1min data, a bounded 1,000-row first-page query using the exact full-row `DISTINCT ON` shape completed in 1.63 ms on a warmed run (the first cold/concurrent observation was 7.64 s; a repeat narrowed projection was 2.99 ms). Treat the 7.64 s sample as a transient outlier, not a stable baseline.
- The actual exclusive-cursor second-page query, with a literal cursor obtained from page 1, used `ix_market_events_pair_interval_closed_ts_v2`, returned 1,000 rows and completed in 154.16 ms. It scanned 87 shared-hit blocks and no disk-read blocks. This confirms the timestamp bound is included in the index condition for this tested query.
- A combined CTE experiment intended to simulate two pages took 5.99 s because the planner/execution shape for a cursor derived from a materialized page CTE differed materially from the application's parameterized cursor query. Do not use that CTE timing as the expected sequential repository-page latency. The direct literal-cursor query is closer to the application's second-page call.
- A bounded sample of 1,000 recent `sky_jpy`/1min payloads averaged 162 bytes (maximum 172 bytes); the earlier slow sample is not explained by unusually large payload JSON.
- Planner estimate remains low (84 rows vs 1,001 actual rows at the index scan for a 1,000-row page). This deserves a statistics/estimation follow-up, but it does not by itself explain the former 15-second timeout. No statistics target, index, schema, or production setting was changed.
- **Production acceptance still open:** these were bounded read-only SQL experiments, not execution through the application repository or backfill worker. Since `MARKET_DATA_CANDLE_REFRESH_ENABLED=false`, the worker remains unavailable (HTTP 503). Do not claim end-to-end pagination latency or throughput improvement until a permitted bounded worker run measures page timings and connection hold duration. Keep the existing 15-second timeout and all readiness thresholds unchanged.


## Stage 8.13 follow-up — sequential page and prepared-plan audit (2026-12-06, approximately 13:00 UTC)

This section extends the 12:52 UTC audit above. It records bounded read-only SQL observations only; it does not close application-level acceptance.

### Render deployment and safety
- Latest roadmap commit `bef0369638406e3c187b637d358f16348a3b6f02` deployed as `dep-dcalkoc0916s73dpjbn0`, Live at 12:53:14 UTC.
- New instance `srv-dc992o7lk1mc73e6o2og-cc6s8` completed startup at 12:53:11 UTC. Its `/api/v1/health` requests repeatedly returned HTTP 200; `/dashboard` and `/api/v1/paper/auth/status` also returned HTTP 200. The previous instance shut down cleanly.
- Startup preflight continued to report `TRADING_MODE=paper`, `LIVE_TRADING_ENABLED=false`, Gemini configured, `MARKET_DATA_CANDLE_REFRESH_ENABLED=false`, and `PAPER_POSITION_SCHEDULER_AUTOSTART=false`. Do not silently change these operator controls.

### Sequential page observations
All runs below used read-only `EXPLAIN (ANALYZE, BUFFERS)` inside a transaction with a local 15-second statement timeout. These are direct SQL timings, not application worker timings.

- Four sequential `sky_jpy` / `1min` pages of 1,000 rows completed in 4.50 s, 2.67 s, 2.35 s, and 3.20 s. Every page used `ix_market_events_pair_interval_closed_ts_v2`; pages 2–4 applied the exclusive timestamp cursor in the index condition. Pages returned the expected row counts, without overlap in the cursor chain. Shared-buffer activity was modest (44–137 hits per page); pages 3 and 4 each read 16 shared blocks from disk.
- A warmed repeat of the first `1min` 1,000-row page completed in 0.85 s. This variability means the 2.3–4.5 s sequence is not a stable latency baseline.
- For `sky_jpy` / `5min`, the first 1,000-row page took 6.73 s on the first observation (15 shared reads) and 0.97 s on a warmed repeat. The following exclusive-cursor page returned the remaining 920 rows in 3.66 s (14 shared reads).
- The `15min` 640-row query completed in 2.66 s (10 shared reads).
- A warmed `1min` page-size comparison measured 250 rows at 16 ms, 500 rows at 0.21–0.29 s, and 1,000 rows at 0.85 s. These are individual warm SQL probes; they do not include the full 9,600-row multi-page load, pool checkout, Python validation, or inter-page connection setup. Smaller pages increase round trips. There is not enough evidence to change `CANDLE_HISTORY_PAGE_SIZE=1_000`; retain it until a bounded application run compares total load time and connection hold time.

### Prepared-statement plan investigation
- A parameterized prepared-query probe under `force_custom_plan` selected the intended partial index `ix_market_events_pair_interval_closed_ts_v2`.
- The same query under `force_generic_plan` selected `ix_market_events_pair_type_timestamp_received`, filtered the JSON timeframe afterward, and introduced an Incremental Sort. Its estimated total plan cost was about 5,133 versus about 97 for the custom plan. This demonstrates a possible generic-plan regression if generic plans are used.
- The production engine configuration in `src/sanny_crypto/database.py` explicitly sets asyncpg `statement_cache_size=0` and SQLAlchemy `prepared_statement_cache_size=0` for Supavisor transaction mode, which is intended to avoid named prepared-statement caching. The generic-plan probe is therefore a contrast/worst-case, not evidence that the live app is currently using that plan. Do not change the connection configuration based on this probe.
- The planner continues to underestimate a 1,000-row `sky_jpy` page (estimated 84 rows, actual 1,001 at the index scan). Index expression statistics show timeframe distribution of roughly 79.3% 1m, 15.5% 5m and 5.2% 15m; no extended-statistics object exists on `market_events`. This is an estimation lead only; no statistics target, extended statistics, index or schema change was made.
- A narrow three-column projection still chose an Index Scan rather than Index Only Scan; its ANALYZE probe reached the 15-second statement timeout. A non-ANALYZE plan showed the same underlying relation scan. Do not assume projection reduction alone resolves the latency, and do not add a covering index without further evidence.

### Error/log correlation and remaining acceptance
- The inspected 12:35–13:00:30 UTC PostgreSQL log window contained no application SQL error mentioning `market_events`. The observed PostgREST 57014 events were metadata-introspection queries; the postgres_exporter 57014 event was a `pg_stat_statements` metrics query; management API 08006 entries were connection disconnects. These are not evidence of a production candle-history query failure.
- Supabase management SQL calls intermittently failed at connection checkout; a narrow projection was also explicitly canceled by its 15-second statement timeout. Treat these as limitations of the diagnostic session and not as application acceptance results.
- **Stage 8.13 remains OPEN.** The production backfill/readiness worker is still unavailable because candle refresh remains operator-disabled (the authenticated cycle endpoint is expected to return HTTP 503 under this configuration). All measurements above are SQL-only. Do not claim production worker page timings, readiness improvement, full-universe history readiness, or end-to-end throughput until a permitted bounded worker run measures per-page duration, connection checkout/hold time, returned row counts, and fail-closed behavior.
- Keep the existing 1,000-row page size, 15-second per-page timeout, exact 9,600 / 1,920 / 640 history thresholds, exclusive cursor semantics, latest-revision selection, closed-candle filtering, and all trading/data/risk gates unchanged. No orders, fills, or live-trading paths were exercised.


## Stage 8.28 — Bitbank fee fidelity and independent candle refresh (2026-12-07, 01:20 UTC)

### Verified code and deployment
- Pair-specific Bitbank taker-fee metadata is passed from the pair catalogue into autonomous strategy research as `fee_bps_per_side` with a `fee_source`. The research service forwards both into `StrategyResearchEngine.evaluate`; candidate round-trip cost uses the selected fee on both sides plus configured slippage on both sides and the spread buffer. If metadata is absent, the configured fee assumption remains the fallback.
- Compatibility test doubles were updated for the new fee arguments. GitHub Actions for the latest commit `6e5b8ea9f56e794cbc74c3527481195aa2c01035`: CI run 1002 succeeded; Tailwind build run 28 succeeded.
- Latest Render deployment `dep-dcb0cc0jp5vs73ahqipg` for commit `6e5b8ea` is Live. The running service's health endpoint returned HTTP 200.
- Candle refresh worker now runs independent bounded loops: 1m on the configured fast cadence, and 5m/15m on a 600-second cadence. This prevents a multi-minute slow-timeframe cycle from delaying the next 1m refresh. Production logs verified a 5m/15m cycle completed with 86 requests, 602 selected candles, zero failures (01:05:18 UTC), while the separate 1m loop continued and completed cycles with 43 requests and zero failures (including 01:09:43, 01:12:28, and 01:17:18 UTC).
- Historical backfill cycle at 01:17:27 UTC reported scanner_eligible=19, history_universe=43, pairs_needing_history=1, readiness_query_failures=0, tasks_attempted=3, completed=3, partial=0, failed=0, deferred=0.
- Strategy engine inspection confirms the supplied pair-specific fee is used in the round-trip cost hurdle; it is not merely a display field.

### Production readiness snapshot (01:20 UTC)
- Read-only candle-event aggregation: 43 pairs total; 27 met all three history thresholds (9,600 x 1m, 1,920 x 5m, 640 x 15m) and the 1m freshness gate; 33 had a fresh 1m candle (age <=300s); 11 remained below at least one full-history threshold. Do not claim full-universe readiness. Continue bounded backfill and recheck.
- The latest persisted autonomous entry audit was still the 00:16:40 UTC record at the time of this check: state=no_trade, 19 eligible/evaluated pairs. Gemini used `gemini-3.5-flash-lite` fallback after primary 429/503 errors in that older audit. No newer persisted decision audit was present in the queried table at 01:20 UTC, so post-deploy Gemini primary/fallback behavior remains unverified.
- Paper order count remains 0. Startup preflight confirms `TRADING_MODE=paper` and `LIVE_TRADING_ENABLED=false`. Keep live trading disabled; do not weaken entry, cost, backtest, walk-forward, or portfolio-risk gates to manufacture trades.

### Next work
1. Verify the next persisted auto-entry audit after the latest deployment, including Gemini primary/fallback model, per-pair fee source, Python rejection reasons, and whether walk-forward validation is reached.
2. Continue checking the 11 below-threshold pairs and determine which are genuine historical gaps versus pairs with insufficient available listing history; preserve fail-closed readiness.
3. Recheck 1m freshness across all pairs after repeated slow 5m/15m cycles. Keep the independent 600-second slow cadence unless production evidence shows a regression.
4. Add/retain tests proving exact fee metadata reaches the strategy engine and changes the computed round-trip hurdle; never relax cost assumptions to force a candidate.


## Live production handoff — 2026-12-07 (approximately 02:03 UTC)

This update supersedes older deployment/readiness snapshots above where they conflict. Production counts are snapshots and must be rechecked before future acceptance claims.

### Candle refresh cadence regression — FIXED, DEPLOYED, PRODUCTION-OBSERVED
- PR #123 merged to main as `93a4c4afd695e5e911a7109bc3a04364691a2b30`; Render deployment `dep-dcb13sgae00c73ejd9ng` reached Live at 01:56:33 UTC.
- The 1m and 5m/15m refresh loops now measure cadence start-to-start. A refresh that exceeds its configured cadence starts its next pass immediately after finishing; passes do not overlap. This removes the old full post-cycle sleep that made the effective interval exceed the five-minute 1m freshness gate.
- CI #1009 (Ruff + pytest), Tailwind build #35 and PR CI #1008 passed. The new overrun regression test passed.
- Production logs observed 1m refresh durations of 132.8 s, 133.7 s and 89.1 s, each followed by `next_delay_seconds=0.0` and an immediate next cycle. 43 requests per pass, zero provider failures. The 5m/15m phase completed in 267.7 s with 86 requests and zero failures; its 600-second start-to-start cadence calculated a 332.3-second remaining wait.
- Startup preflight confirms `TRADING_MODE=paper`, `LIVE_TRADING_ENABLED=false`, Gemini configured, candle refresh enabled, pair concurrency 2, readiness concurrency 1, paper scheduler autostart enabled and one-hour auto-entry cadence. `/api/v1/health` repeatedly returned HTTP 200.

### Stage 9 — live market-data readiness
- Latest bounded Supabase snapshot around 02:03 UTC: 43/43 pairs had a fresh 1m candle; 32/43 met all three closed-candle history thresholds and freshness gate. Exact thresholds remain 9,600 × 1m, 1,920 × 5m and 640 × 15m.
- Eleven pairs remained history-short at that snapshot:
  - `chz_jpy`: 1m 4,618 / 5m 911 / 15m 301
  - `grt_jpy`: 8,938 / 1,775 / 589
  - `imx_jpy`: 6,058 / 1,199 / 397
  - `klay_jpy`: 8,935 / 1,774 / 588
  - `lpt_jpy`: 8,904 / 1,486 / 492
  - `mona_jpy`: 6,024 / 1,198 / 396
  - `oas_jpy`: 6,024 / 1,198 / 396
  - `omg_jpy`: 7,464 / 1,198 / 396
  - `op_jpy`: 3,267 / 647 / 213
  - `qtum_jpy`: 6,024 / 1,198 / 396
  - `xym_jpy`: 6,022 / 1,198 / 396
- Backfill remains intentionally bounded: rotating four-pair readiness batches per five-minute cycle, one readiness query at a time, and at most 12 historical tasks per cycle. This controls load on the shared Supavisor pool; a full 43-pair readiness sweep therefore takes multiple cycles. A recent cycle completed 3/3 attempted tasks with zero failures and zero deferrals. The scheduler table contained 1,140 completed `candle-bf-*` task rows at the inspected snapshot.
- Production pagination is now exercised by the readiness worker. Example: `ada_jpy` loaded 9,600 × 1m rows in 10 pages (22.8 s total; about 1.9–2.5 s/page), 1,920 × 5m rows in 2 pages (4.6 s), and 640 × 15m rows in 1 page (2.0 s). Stage 8.13 still needs broader full-universe observation, measured DB checkout/connection hold time, and concurrency/load acceptance before closure.

### Stage 7 — security and release integrity
- Database access check: all 16 public tables had RLS enabled; zero table grants were found for `anon` or `authenticated` in the inspected grant query.
- The current Render service environment contains a `GEMINI_API_KEY` variable name; its value was never read or printed. Current `.env.example` has a blank `GEMINI_API_KEY=` assignment.
- **Security blocker:** scheduled full-history Gitleaks run #131 scanned 1,215 commits and found one `generic-api-key` match in historical `.env.example` line 24, commit `d6a7ea555f9c8224dd78eeb708250fc263112503` (2026-12-03). The assignment was not a labelled placeholder and appeared credential-like. Value was redacted and must not be copied into logs/chat. Treat it as potentially exposed until the provider key has been revoked/rotated. PR diff-only Gitleaks checks passing does not clear this historical finding.
- Rotate the Gemini key in Google AI Studio, replace the Render `GEMINI_API_KEY` environment value and GitHub Actions `GEMINI_API_KEY` secret, verify the new key works, then revoke/delete the old key. Never paste either value into chat.
- The existing manual workflow `.github/workflows/one-time-history-secret-cleanup.yml` can blank historical `GEMINI_API_KEY` assignments, but it force-pushes **all branches and tags**. This destructive rewrite has not been run. It requires the user's separate explicit authorization after rotation; collaborators may need to re-clone or carefully re-sync. Do not run it based solely on the general project-continuation request.
- GitHub main branch protection/rulesets remain unconfigured in the inspected API snapshot; no branch-protection/ruleset write action was available in the current connected toolset.

### Scheduler, paper ledger and research acceptance
- The crypto paper scheduler workflow timeout is now 45 minutes (previously 20); main CI #1006 and Tailwind #32 passed for that change. Historical scheduled run #40 was cancelled at the previous 20-minute timeout. No post-change scheduled run had appeared in the inspected run list by approximately 02:03 UTC, so 45-minute workflow runtime acceptance remains open.
- Last persisted autonomous entry audit remains 01:26:16 UTC: `no_trade`, 19 scanner-eligible pairs evaluated. Do not infer a new Gemini decision audit from the scheduler lease heartbeat.
- Paper ledger snapshot: 0 paper orders, 0 fills, 0 open positions and 0 realized exits. This is an honest no-trade state, not a failed synthetic execution test. Stage 12 remains open until a genuine candidate naturally passes all existing gates and its simulated order/fill/exit lifecycle is reconciled.
- Shadow outcomes: 276 total, 50 fully resolved, 226 pending at the inspected snapshot. These are observational markouts, not fills or realized paper P&L. Stage 13 remains open pending horizon resolution and adequately sized out-of-sample/paper-forward evidence.
- Bitbank private account panel exists but a user-authenticated production refresh and independent confirmation that the key is Read Only (`参照`) remain outstanding.
- Stage 14 remains open: backup/restore drill, rollback test, alerting/monitoring, retention/partitioning and capacity/uptime plan.

### Next sequence
1. User rotates Gemini credential in provider console and updates both Render and GitHub Actions secret stores; old key is revoked only after new key is verified.
2. Obtain separate explicit authorization before executing the all-branches/all-tags history rewrite workflow.
3. Observe the next scheduled crypto paper workflow run under its 45-minute timeout and validate restart recovery without force-running or changing auto-entry cadence.
4. Continue bounded 43-pair history backfill and monitor DB pool/query latency; preserve all readiness thresholds.
5. Complete Bitbank read-only account smoke test with the user signed in and key permission mode verified out of band.
6. Await a genuine qualified paper opportunity; keep all strategy, cost, risk and freshness gates unchanged. Complete lifecycle/research/operations acceptance only with real evidence.
