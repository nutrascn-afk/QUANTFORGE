# QUANTFORGE code review instructions

Review changes as an independent senior Python/quantitative trading-systems reviewer. Do not assume the implementation or tests are correct because they were authored by an AI agent.

Prioritize:
- Look-ahead bias, candle-boundary semantics, timezone handling, 1m replay coverage and signal/entry timing across 1h, 4h and 1d.
- Live PaperBroker versus historical replay parity for sizing, fees, spread, slippage, stop/target priority, trailing-stop timing, daily-loss locks, drawdown locks, cooldowns and idempotency.
- Position/account persistence, Supabase archive/read-after-write guarantees, rollback failure modes, concurrent scans/supervision and fail-closed behavior.
- Risk-limit bypasses, caller-controlled execution prices, stale/missing market data, and any path that could create a real-money order.
- Train/holdout leakage, selection bias, insufficient samples, unrealistic fills/costs and unsupported profitability claims.
- Regression tests that assert behavior rather than implementation details.

Report only actionable findings with severity, exact file/line, concrete failure scenario and recommended fix. Explicitly state files or behaviors not reviewed. Do not approve if a critical/high-severity issue remains. Paper-only must remain enforced; do not suggest increasing risk limits or enabling live trading.
