# Phase 6.19 — Full-universe coin decision audit

## Problem found in production

A live audit at 12:29 JST on 2026-12-05 recorded 19 scanner-eligible JPY pairs. The dashboard showed only a small subset for two reasons:

1. The audit writer silently sliced Gemini assessments and Python validations to the first three items, despite the runner's configured 200-pair capacity.
2. The dashboard extracted pair names only when a rejection code ended in `:{pair}`. Market-data blockers use `market_snapshot_unavailable:{pair}:{detail}`, so those coin names were not recovered into the explorer.

Consequently, many eligible coins disappeared from the coin-wise view. This was not proof that the scanner only knew three pairs.

## Changes

- Persist up to 200 Gemini assessments and 200 Python validation records per cycle.
- Persist up to 400 bounded rejection reasons, enough to retain pair-level blockers across a 200-pair universe.
- Extract pair IDs from market snapshot unavailable/build-failed, missing ticker, Gemini gate and Python gate reason formats.
- Render data-readiness blockers as `Market data pending · AI review হয়নি`, not as an AI rejection or approval.
- Include pair records with no AI review in the dashboard's not-evaluated filter.
- Keep raw prompts, provider responses, keys, credentials and unapproved fields excluded from the audit payload.

No database migration is required: the existing JSON audit columns store the larger bounded arrays.

## Safety and behavior

- This is an audit/dashboard completeness fix. It does not increase the number of AI requests per cycle or override the 3,600-second paper-entry cadence.
- Scanner eligibility still uses the full JPY spot universe up to the configured 200-pair cap.
- Candle history, freshness, continuity, Gemini-first review, Python strategy validation, walk-forward selection, microstructure and portfolio-risk gates are unchanged.
- Missing history remains pending / not evaluated; it must never be presented as an AI-approved candidate.
- No paper order is forced and live trading remains disabled. Keep `TRADING_MODE=paper` and `LIVE_TRADING_ENABLED=false`.

## Verification

Regression tests cover saving more than three coin assessments and validations, recovering a pair from data-blocker reason codes, and surfacing those pairs in the not-evaluated dashboard filter.
