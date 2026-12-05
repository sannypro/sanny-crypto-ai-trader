# Phase 6.28 — Abandoned autonomous-entry recovery

## Problem

The persistent `autonomous-paper-entry` scheduler job used the repository-wide default stale timeout of 60 minutes. If a process exited after claiming the job but before completing it, the row could remain in `running` state and block another entry attempt until the full timeout elapsed.

## Change

- The paper scheduler now supplies a 15-minute stale timeout specifically for autonomous entry.
- The normal entry cadence remains one hour for completed jobs.
- The shared `paper-position-manager` database lease still gates every scheduler pass, preventing concurrent active scheduler workers.
- A recovered job is marked with the existing interrupted/abandoned recovery diagnostic and is completed through the existing success/error path.

## Verification

A regression test starts a persistent entry job, simulates an abandoned run, and verifies the scheduler reclaims it after 15 minutes rather than waiting for the hourly cadence.

No trade criteria, position sizing, fees, risk limits, market-data readiness thresholds, AI provider order, or live-trading settings are changed. The system remains paper-only.
