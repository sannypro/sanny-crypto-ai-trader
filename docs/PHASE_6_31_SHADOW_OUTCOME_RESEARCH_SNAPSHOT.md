# Shadow outcome research snapshot — 2026-12-06

**Snapshot time:** approximately 05:51 UTC  
**Mode:** hypothetical skipped-trade outcomes only; no real or paper fills are represented.

## Sample coverage

| Horizon | Resolved | Pending | Unavailable |
|---|---:|---:|---:|
| 1 hour | 98 | 20 | 0 |
| 4 hours | 50 | 68 | 0 |
| 24 hours | 0 | 118 | 0 |

Total tracked shadow outcomes: **118**.

## Hypothetical net outcome summary

| Horizon | Wins | Losses | Mean net return | Median net return |
|---|---:|---:|---:|---:|
| 1 hour | 24 | 74 | -45.03 bps (-0.4503%) | -57.60 bps (-0.5760%) |
| 4 hours | 13 | 37 | -204.12 bps (-2.0412%) | -111.62 bps (-1.1162%) |
| 24 hours | 0 | 0 | Pending | Pending |

The resolved 1-hour and 4-hour samples are currently negative on average and have more negative than positive outcomes. This is useful evidence that many rejected setups did not immediately improve, but it is **not proof of profitability**, nor does it prove the current entry rules are optimal.

## Results by the stage that blocked the hypothetical entry

| Blocked stage | 1h resolved | 1h mean net bps | 4h resolved | 4h mean net bps |
|---|---:|---:|---:|---:|
| Python strategy validation | 80 | -46.1 | 35 | -176.8 |
| Gemini market context | 17 | -37.8 | 14 | -242.3 |
| Provider | 1 | -80.8 | 1 | -625.1 |

These groups have different sample sizes and selection effects. The provider group is especially too small for inference. Do not use these averages alone to relax Python, AI, data-quality, microstructure, or portfolio risk gates.

## Interpretation and next steps

1. Allow 4-hour and 24-hour horizons to mature; do not treat pending observations as losses or wins.
2. Keep the current conservative paper-only entry controls unchanged while the sample accumulates.
3. Compare rejected outcomes with actual paper fills only after a genuine eligible signal is approved and executed by the paper simulator.
4. Evaluate strategies with out-of-sample walk-forward results and cost-adjusted returns; keep those separate from this rejected-signal shadow sample.
5. Investigate the recurring Gemini primary HTTP 429 separately. The latest audit showed the configured Gemini fallback model returning assessments; do not interpret a fallback response as a primary-model success.

No live trading, synthetic ledger rows, or forced entries were used to produce this snapshot.
