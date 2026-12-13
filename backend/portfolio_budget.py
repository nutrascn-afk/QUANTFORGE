"""Deterministic correlation-only portfolio budget; volatility haircuts live in risk_throttle."""
from __future__ import annotations

import math
import numpy as np
import pandas as pd


def _returns(frame):
    if frame is None or len(frame) < 61 or "close" not in frame:
        return None
    close = pd.to_numeric(frame["close"], errors="coerce")
    values = close.pct_change().replace([np.inf, -np.inf], np.nan).dropna().tail(250)
    if len(values) < 60:
        return None
    return values


def dynamic_risk_budget(frames, symbol, open_positions=None, min_observations=60):
    """Return a 0..1 risk multiplier from inverse volatility and held-position correlation.

    Volatility is measured for diagnostics only. It is not applied as a second
    haircut because risk_throttle already owns volatility/event scaling.
    Correlation to held positions may reduce the configured risk_per_trade;
    hard broker exposure, daily-loss, and drawdown limits remain unchanged.
    """
    frames = frames or {}
    returns = {name: _returns(frame) for name, frame in frames.items()}
    returns = {name: series for name, series in returns.items() if series is not None}
    target = returns.get(symbol)
    if target is None or len(target) < min_observations:
        return {"status": "insufficient_data", "symbol": symbol, "risk_scale": 0.0,
                "reason": "Insufficient aligned return history; new risk allocation blocked.",
                "observations": 0 if target is None else int(len(target))}

    volatilities = {name: float(series.std(ddof=1)) for name, series in returns.items()}
    eligible = {name: vol for name, vol in volatilities.items()
                if math.isfinite(vol) and vol > 1e-12}
    target_vol = eligible.get(symbol)
    if target_vol is None:
        return {"status": "invalid_volatility", "symbol": symbol, "risk_scale": 0.0,
                "reason": "Target volatility is zero or invalid; new risk allocation blocked."}
    # Exactly one volatility haircut is applied by quant_research.risk_throttle.
    # This layer handles correlation only, avoiding multiplicative double-counting.
    volatility_scale = 1.0

    held = set((open_positions or {}).keys()) if isinstance(open_positions, dict) else set()
    correlations = []
    for other in held - {symbol}:
        peer = returns.get(other)
        if peer is None:
            continue
        aligned = pd.concat([target.rename("target"), peer.rename("peer")], axis=1, join="inner").dropna()
        if len(aligned) >= min_observations:
            corr = float(aligned["target"].corr(aligned["peer"]))
            if math.isfinite(corr):
                correlations.append({"symbol": other, "correlation": round(corr, 4)})

    max_abs_corr = max((abs(item["correlation"]) for item in correlations), default=0.0)
    if max_abs_corr <= 0.70:
        correlation_scale = 1.0
    elif max_abs_corr >= 0.90:
        correlation_scale = 0.25
    else:
        correlation_scale = 1.0 - 0.75 * ((max_abs_corr - 0.70) / 0.20)

    scale = max(0.0, min(1.0, correlation_scale))
    return {"status": "complete", "symbol": symbol,
            "risk_scale": round(scale, 4),
            "volatility": round(target_vol, 8),
            "volatility_scale": round(volatility_scale, 4),
            "correlation_scale": round(correlation_scale, 4),
            "max_abs_correlation_to_held": round(max_abs_corr, 4),
            "held_correlations": correlations,
            "observations": int(len(target)),
            "universe_size": len(eligible),
            "method": "Correlation-only portfolio budget; volatility scaling is owned by risk_throttle",
            "policy": "Risk multiplier is capped at 1.0; volatility is not multiplied twice and hard broker limits remain authoritative."}
