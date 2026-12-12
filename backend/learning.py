"""Continuous paper-trade learning, strategy drift diagnostics and guarded shadow approvals.

Nothing in this module changes production strategy parameters or routes orders.
"""
from __future__ import annotations

import math
from collections import defaultdict

import pandas as pd


def _number(value):
    try:
        result = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return result if math.isfinite(result) else None


def _metrics(trades):
    values = [_number(item.get("pnl")) for item in trades]
    values = [value for value in values if value is not None]
    wins = [value for value in values if value > 0]
    losses = [value for value in values if value < 0]
    gross_profit = sum(wins)
    gross_loss = abs(sum(losses))
    return {
        "trades": len(values),
        "wins": len(wins),
        "losses": len(losses),
        "win_rate": round(len(wins) / len(values), 4) if values else 0.0,
        "net_pnl": round(sum(values), 2),
        "expectancy": round(sum(values) / len(values), 4) if values else 0.0,
        "average_win": round(sum(wins) / len(wins), 4) if wins else 0.0,
        "average_loss": round(sum(losses) / len(losses), 4) if losses else 0.0,
        "profit_factor": round(gross_profit / gross_loss, 4) if gross_loss else (
            None if gross_profit == 0 else "no_losses"
        ),
    }


def analyse_closed_trades(trades, minimum_group=5, window=10):
    """Identify descriptive patterns and degradation; small samples stay inconclusive."""
    clean = []
    for item in trades or []:
        if not isinstance(item, dict):
            continue
        pnl = _number(item.get("pnl"))
        if pnl is None:
            continue
        clean.append({**item, "pnl": pnl})

    groups = defaultdict(list)
    for trade in clean:
        strategy = str(trade.get("strategy") or "unknown")[:80]
        symbol = str(trade.get("symbol") or "unknown")[:40]
        market = str(trade.get("market") or "unknown")[:40]
        regime = str(trade.get("regime") or "unknown")[:40]
        groups[(strategy, market, symbol, regime)].append(trade)

    patterns = []
    degradation = []
    for (strategy, market, symbol, regime), rows in sorted(groups.items()):
        metrics = _metrics(rows)
        if metrics["trades"] >= minimum_group:
            patterns.append({
                "strategy": strategy, "market": market, "symbol": symbol,
                "regime": regime, **metrics,
                "pattern": "positive" if metrics["expectancy"] > 0 else (
                    "negative" if metrics["expectancy"] < 0 else "neutral"
                ),
            })
        if len(rows) >= 2 * window:
            prior = _metrics(rows[-2 * window:-window])
            recent = _metrics(rows[-window:])
            if prior["trades"] >= window and recent["trades"] >= window:
                expectancy_drop = prior["expectancy"] - recent["expectancy"]
                prior_pf = prior["profit_factor"] if isinstance(prior["profit_factor"], (int, float)) else None
                recent_pf = recent["profit_factor"] if isinstance(recent["profit_factor"], (int, float)) else None
                pf_drop = (prior_pf - recent_pf) if prior_pf is not None and recent_pf is not None else None
                is_degraded = (
                    (prior["expectancy"] > 0 >= recent["expectancy"])
                    or (expectancy_drop > max(abs(prior["expectancy"]) * 0.5, 1e-9)
                        and recent["expectancy"] < prior["expectancy"])
                    or (pf_drop is not None and pf_drop >= 0.5 and recent["expectancy"] < prior["expectancy"])
                )
                degradation.append({
                    "strategy": strategy, "market": market, "symbol": symbol,
                    "regime": regime, "status": "degraded" if is_degraded else "stable_or_inconclusive",
                    "prior": prior, "recent": recent,
                    "expectancy_change": round(recent["expectancy"] - prior["expectancy"], 4),
                    "profit_factor_change": round(pf_drop, 4) if pf_drop is not None else None,
                    "warning": "Diagnostic only; no automatic strategy disablement.",
                })

    winners = sorted((p for p in patterns if p["pattern"] == "positive"),
                     key=lambda p: (p["expectancy"], p["profit_factor"] if isinstance(p["profit_factor"], (int, float)) else 0),
                     reverse=True)
    losers = sorted((p for p in patterns if p["pattern"] == "negative"),
                    key=lambda p: (p["expectancy"], p["net_pnl"]))
    degraded = [item for item in degradation if item["status"] == "degraded"]
    return {
        "status": "complete" if clean else "insufficient_history",
        "closed_trades": len(clean),
        "overall": _metrics(clean),
        "patterns": patterns,
        "winners": winners[:20],
        "losers": losers[:20],
        "strategy_degradation": degradation,
        "degraded_count": len(degraded),
        "minimum_group_size": minimum_group,
        "comparison_window": window,
        "policy": "Descriptive paper-trade analysis only. No causal inference, strategy disablement, parameter activation or order changes.",
    }


def shadow_champion_decision(current, candidate, minimum_trades=120):
    """Compare a human-approved research-only champion with a fresh complete OOS validation.

    Missing/stale data is inconclusive and must not trigger rollback. Rollback is only
    justified by a measurable deterioration on all required markets.
    """
    if not isinstance(candidate, dict):
        return {"action": "retain_shadow" if current else "reject", "reason": "Validation payload unavailable."}
    if not current and candidate.get("status") != "eligible_for_human_review":
        return {"action": "reject", "reason": "Candidate did not pass walk-forward eligibility."}
    metrics = candidate.get("walk_forward") or {}
    markets_tested = int(metrics.get("markets_tested", 0) or 0)
    markets_required = int(metrics.get("markets_required", 6) or 6)
    trades = int(metrics.get("oos_trades", 0) or 0)
    score = _number(metrics.get("average_return_pct"))
    drawdown = _number(metrics.get("average_max_drawdown"))
    if markets_tested < markets_required or trades < minimum_trades or score is None or drawdown is None:
        return {"action": "retain_shadow" if current else "reject", "reason": "Validation inconclusive: insufficient fresh six-market out-of-sample coverage; no rollback on missing data."}
    if current:
        old = current.get("validation") or {}
        old_score = _number(old.get("average_return_pct"))
        old_drawdown = _number(old.get("average_max_drawdown"))
        if old_score is not None and old_drawdown is not None:
            worsened = score < old_score - max(abs(old_score) * 0.20, 0.10)
            drawdown_worsened = drawdown > old_drawdown + 0.02
            if worsened or drawdown_worsened:
                previous = current.get("previous")
                return {"action": "rollback_shadow", "restored": previous,
                        "reason": "Complete six-market validation materially worsened; previous research champion restored."}
    if candidate.get("status") != "eligible_for_human_review":
        return {"action": "retain_shadow", "reason": "Fresh validation did not qualify a replacement, but no material deterioration justified rolling back the current shadow benchmark."}
    return {"action": "retain_shadow", "reason": "Candidate passed the guarded comparison; human approval is still required."}
