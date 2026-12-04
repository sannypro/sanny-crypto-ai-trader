# Phase 6.11 — Private paper-entry decision audit

## Purpose

Make autonomous paper-entry NO TRADE outcomes diagnosable across process restarts and GitHub Actions runs. Each completed autonomous-entry cycle writes one bounded audit row to \`paper_entry_decision_audits\`.

## Recorded evidence

The private audit stores:
- Cycle timestamp and final state.
- Scanner-eligible and evaluated-pair counts.
- Selected pair, strategy and walk-forward selection status, when present.
- Bounded Gemini assessment fields, thesis, observations, risk flags and data gaps.
- Python validation state, passing strategy names and deterministic rejection reasons.
- Paper-execution state, risk state and execution rejection reasons.

Evidence is capped to three Gemini assessments, three Python validations and bounded reason/observation counts and string lengths. The audit stores no raw market snapshot, full prompt, request headers, API key, raw provider error body or credentials.

## Storage and access

The table is added to the existing SQLAlchemy metadata and created by the paper repository's normal initialization. PostgreSQL Row Level Security is enabled by the existing private-by-default metadata initializer. No \`anon\` or \`authenticated\` policy or Data API grant is added. The audit has no public HTTP read endpoint; it is intended for private Supabase operations and internal diagnostics.

## Failure behavior

Audit persistence is best-effort and does not alter a completed paper execution result. If the audit insert fails, the exception class is logged and the cycle result remains unchanged. In that rare case the returned response has no \`decision_audit_id\`, so the missing record is visible rather than silently fabricated.

## Trading safety

This phase does not change the Gemini-first order, Python confirmation, walk-forward gates, news/microstructure/portfolio-risk gates, one-hour entry cadence, paper starting balance or execution simulator. It does not submit exchange orders and does not enable live trading. A cycle may correctly end in NO TRADE; the audit records why rather than forcing an entry.
