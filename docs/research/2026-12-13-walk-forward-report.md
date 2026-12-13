# QUANTFORGE — Corrected historical walk-forward research

**Status: Corrected and validated**

**Run:** GitHub Actions `49141064635`  
**Artifact:** [`quantforge-strategy-research` (artifact ID `16687887354`)](https://github.com/nutrascn-afk/QUANTFORGE/actions/runs/49141064635/artifacts/16687887354)  
**Artifact ZIP SHA-256:** `01fd8ceed19bc7bd0ea63f5968d1c4a514d418c27a9012e2a7e6f1abd2ef4d4b`  
**JSON SHA-256:** `3126e635dd4e7ad3a59f63886722df5ad1420ece6743fbf429b506ad2fab7f26`  
**Data source:** CCXT / Coinbase Exchange, BTC/USD  
**Window:** 2026-06-16 17:31 UTC to 2026-12-13 17:31 UTC (180 days requested)  
**Execution data:** 259,201 one-minute bars; 0 detected missing-minute gaps  
**Split:** chronological 70% training / 30% untouched holdout  
**Estimated costs:** 0.10% fee per side, 2 bps spread, 3 bps slippage  
**Risk settings in the experiment:** 0.5% nominal risk fraction, 3% daily loss limit, 10% maximum drawdown. No production risk limits were changed.

## Method and validity

The corrected run uses the fixed intrabar engine. Signals are generated from completed higher-timeframe bars only; execution and stop/target supervision use the one-minute tape. The trailing ATR input is based on completed hourly bars. The run compared 1h, 4h and 1d signal timeframes, strategy-family filters, long-only vs. long/short, and fixed vs. trailing exits.

Candidate selection used training data only. The predeclared score penalizes maximum drawdown and requires at least 10 training trades and a finite profit factor. The selected configuration was frozen before its untouched holdout was evaluated. Holdout metrics were not used for selection.

This is read-only Paper research: no broker, account, order, Paper balance, or production risk setting was accessed or changed.

## Results

| Signal timeframe | Selected on training only | Training return | Training trades | Training PF | Training max DD | Untouched holdout return | Holdout trades | Holdout PF | Holdout max DD | Outcome |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---|
| 1h | Momentum, long-only, trailing | +1.0256% | 17 | 1.4712 | 1.3803% | -2.3857% | 10 | 0.2346 | 3.0675% | Failed OOS |
| 4h | Momentum, long-only, trailing | -0.8180% | 13 | 0.6512 | 1.8322% | -0.5610% | 1 | 0.0000 | 0.5652% | Failed OOS; insufficient holdout trades |
| 1d | No eligible configuration | — | — | — | — | — | — | — | — | No training candidate |

The 1h training selection produced a positive return, but its untouched holdout lost 2.3857%, with only 20% winners and a 0.2346 profit factor. The 4h selection was already negative in training and produced only one holdout trade. For 1d, no configuration produced at least 10 training trades with a finite profit factor.

The global training-only winner was 1h / `momentum|long_only|trailing`, with a training score of -0.3547. It did **not** pass the predeclared holdout checks.

## Decision

**Decision: No strategy promotion**

**No training-selected winner passed the predeclared out-of-sample checks. Do not change the active strategy, enable a research candidate, or increase risk.** Unselected configurations were not tested on the holdout, by design, to avoid holdout fishing. Keep the current Paper strategy and production risk limits unchanged.

The positive 1h training result did not persist in the untouched holdout. The holdout samples are too small to support a robust profitability claim, especially for 4h and 1d. This is a negative/insufficient result, not evidence of improved profitability.

The complete JSON artifact contains every tested configuration, trade log, and detailed metrics. Historical OHLCV replay cannot guarantee fills or fully reproduce queue position, market impact, financing, or all real-world execution effects.

## Implementation record

The Paper-only safeguards and corrected research tooling were merged to `main` in pull request [#70](https://github.com/nutrascn-afk/QUANTFORGE/pull/70). No research-selected strategy was promoted, no production risk limit was changed, and no Paper account reset was performed.
