> **SUPERSEDED / INVALIDATED — do not use these results.** A subsequent audit found that the intrabar engine included the forming higher-timeframe signal candle in regime/volatility context during this run. The look-ahead was fixed in commit `38f80b6965b041f3580b9f9aac11b6d29ca33dbd`. A corrected research run must replace this report before any strategy conclusion is accepted.

# QUANTFORGE — Historical walk-forward research

**Run:** GitHub Actions `49136893422`  
**Artifact:** `quantforge-strategy-research` (SHA-256 `94bcb673810d3e10f1685f1e06b7d3c11b216030eb9cd026edbd6abfef62eddf`)  
**Data source:** CCXT / Coinbase Exchange, BTC/USD  
**Window:** 2026-06-16 16:53 UTC to 2026-12-13 16:53 UTC (180 days requested)  
**Execution data:** 259,201 one-minute bars; 0 detected missing-minute gaps  
**Split:** chronological 70% training / 30% untouched holdout  
**Estimated costs:** 0.10% fee per side, 2 bps spread, 3 bps slippage  
**Risk settings in the experiment:** 0.5% nominal risk fraction, 3% daily loss limit, 10% max drawdown. No production risk limits were changed.

## Method

The runner compared 1h, 4h and 1d signal timeframes; strategy-family filters; long-only vs. long/short; and fixed exits vs. trailing exits. Higher-timeframe candidates were executed against 1m bars. Candidate selection used training data only, with the predeclared score penalizing drawdown and requiring at least 10 training trades and a finite profit factor. Holdout metrics were not used for selection.

## Results

| Signal timeframe | Selected on training only | Training return | Training trades | Training profit factor | Untouched holdout return | Holdout trades | Holdout profit factor | Outcome |
|---|---|---:|---:|---:|---:|---:|---:|---|
| 1h | Momentum, long-only, trailing | +1.7983% | 16 | 1.8882 | -1.2620% | 8 | 0.5049 | Failed OOS |
| 4h | Mean reversion, long/short, trailing | +1.8923% | 11 | 2.7730 | -1.4345% | 4 | 0.0000 | Failed OOS |
| 1d | No eligible configuration | — | — | — | — | — | — | Fewer than 10 training trades for every configuration |

The 4h training selection had a 0.8841% maximum drawdown and 11 trades; the holdout had 1.9191% maximum drawdown and four losing trades. The 1h training selection had a 1.5237% maximum drawdown; its holdout had a 2.1100% maximum drawdown.

## Decision

**No configuration passed the predeclared out-of-sample checks. Do not change the active strategy, enable a candidate, or increase risk.** The positive training returns did not persist in the untouched holdout. The holdout samples are also too small (8 and 4 trades) to support a robust conclusion or satisfy the 30-trade review threshold. This is a negative/insufficient result, not evidence of improved profitability.

The complete JSON artifact contains every tested configuration, trade log, and detailed metrics. Historical OHLCV replay cannot guarantee fills or model queue position, market impact, financing, or all real-world execution effects.
