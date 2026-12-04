# Phase 6.12.3 — Private decision-to-fill attribution

Date: 2026-12-04 (UTC)
Status: Verified

## Purpose

Connect a completed autonomous paper-entry decision audit to the stable identifiers of the paper order and simulated fill that resulted from that decision. This enables later server-side analytics to count fills and reconcile outcomes without guessing from timestamps, pairs or strategy labels.

## Implementation

The existing private `paper_entry_decision_audits.execution_summary_json` now stores two bounded internal references when a paper execution result contains an order:

- `paper_order_id`: the stable ID of the paper ledger order.
- `paper_fill_id`: the fill ID read from the paper ledger using that order ID.

A no-trade or blocked decision without an order keeps these references null/absent. The references are stored only inside the private decision audit record. The existing paper order and fill ledgers are unchanged.

## Compatibility and privacy

- No database column or migration was added; the references use the existing JSON summary column.
- No new public HTTP endpoint was added.
- No Gemini raw response, prompt, API key, provider body, or market snapshot is stored.
- PostgreSQL RLS and existing anon/authenticated/PUBLIC privilege revocations for the audit table remain unchanged.
- Public portfolio and order response contracts are unchanged.

## Regression test

A new repository test writes one simulated paper BUY to the isolated SQLite test ledger, persists a corresponding private decision audit, and asserts that the audit's order and fill IDs match the real ledger records. Existing NO TRADE audit and evidence-sanitization tests remain in place.

## Verification

- GitHub Actions CI run #241: success.
- Ruff: all checks passed.
- Pytest: 223 passed.
- Code and test commits: `cd7a92d1f6b10c1fcdc8d1158dc559066f2ea3c3` and `c112788fce4296831022e94c6c69c477cfa2ea71`.

## Safety

This is a persistence and attribution change only. It does not alter the auto-entry selection logic, paper fill logic, virtual account balance, risk gates, scheduler interval, hourly entry cadence, or live-trading configuration. It does not submit an exchange order.
