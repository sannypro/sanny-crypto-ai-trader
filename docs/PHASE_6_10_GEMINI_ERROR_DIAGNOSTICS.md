# Phase 6.10 — Gemini provider failure diagnostics

## Observed issue

A scheduled paper cycle refreshed market data and news successfully, but Gemini primary analysis returned `GeminiInterpretationError`. The runner correctly recorded NO TRADE and did not run Python strategy confirmation or paper execution. The original exception wrapper discarded the provider-specific exception class and HTTP status, making the failure hard to diagnose.

## Change

The Gemini adapter now retains only:
- The provider SDK exception class name
- The HTTP status code when it can be safely read as an integer in the HTTP range

The error body, response payload, request headers, API key and credentials are not retained in the diagnostic fields. The paper-entry response includes these safe fields in its rejection reason, e.g. a provider 503 can be distinguished from a 401/403, 429 or local schema-validation error.

## Trading safety

- Gemini failure remains NO TRADE.
- Python strategy research, walk-forward selection and paper execution are not called after Gemini failure for that candidate.
- No provider fallback model is selected automatically.
- Phase 6.10 itself did not change the retry policy; the bounded policy is added separately in Phase 6.10.1.
- Live trading remains disabled.

## Verification

Regression tests cover extraction of provider exception type/status, ensure the provider's raw error message is not included in the public exception text, and verify that provider failure blocks downstream analysis and execution.
