"""Research-only strategy candidates. Nothing in this module submits or enables orders."""
from __future__ import annotations

import math
import numpy as np
import pandas as pd


def _clean(frame):
    if frame is None or len(frame) < 65 or "close" not in frame:
        return None
    data = frame.iloc[:-1].copy() if len(frame) > 1 else frame.copy()
    data["close"] = pd.to_numeric(data["close"], errors="coerce")
    return data.dropna(subset=["close"])


def momentum_candidate(frame, symbol, lookback=20, threshold=0.025):
    data = _clean(frame)
    if data is None or len(data) < lookback + 30:
        return {"status": "insufficient_data", "symbol": symbol}
    close = data.close
    change = float(close.iloc[-1] / close.iloc[-lookback-1] - 1)
    ema_fast = float(close.ewm(span=20, adjust=False).mean().iloc[-1])
    ema_slow = float(close.ewm(span=50, adjust=False).mean().iloc[-1])
    side = "long" if change >= threshold and ema_fast > ema_slow else (
        "short" if change <= -threshold and ema_fast < ema_slow else None)
    return {"status": "candidate" if side else "no_signal", "symbol": symbol,
            "side": side, "lookback_bars": lookback, "return_pct": round(change, 5),
            "ema_alignment": "bullish" if ema_fast > ema_slow else "bearish",
            "threshold": threshold,
            "warning": "Research candidate only; not routed to the paper broker."}


def adaptive_grid_plan(frame, symbol, levels=7, width_atr=2.5):
    data = _clean(frame)
    if data is None or len(data) < 30:
        return {"status": "insufficient_data", "symbol": symbol}
    close = data.close
    last = float(close.iloc[-1])
    high_low = (pd.to_numeric(data.high, errors="coerce") - pd.to_numeric(data.low, errors="coerce"))
    tr = pd.concat([high_low, (data.high - close.shift()).abs(),
                    (data.low - close.shift()).abs()], axis=1).max(axis=1)
    atr = float(tr.rolling(14).mean().iloc[-1])
    if not math.isfinite(atr) or atr <= 0 or last <= 0:
        return {"status": "unavailable", "symbol": symbol}
    half_width = width_atr * atr
    lower, upper = max(0.0, last-half_width), last+half_width
    prices = np.linspace(lower, upper, max(3, min(int(levels), 15)))
    return {"status": "indicative_plan", "symbol": symbol, "reference_price": round(last, 8),
            "atr": round(atr, 8), "lower": round(float(lower), 8), "upper": round(float(upper), 8),
            "levels": [round(float(x), 8) for x in prices],
            "warning": "Static ATR grid illustration only. No inventory, queue position, fees, funding, gaps or execution simulation."}


def pairs_reversion_candidate(frame_a, frame_b, symbol_a, symbol_b,
                              lookback=120, entry_z=2.0, exit_z=0.5):
    a, b = _clean(frame_a), _clean(frame_b)
    if a is None or b is None:
        return {"status": "insufficient_data", "pair": [symbol_a, symbol_b]}
    joined = pd.concat([a.close.rename("a"), b.close.rename("b")], axis=1, join="inner").dropna().tail(lookback)
    if len(joined) < min(80, lookback):
        return {"status": "insufficient_aligned_data", "pair": [symbol_a, symbol_b],
                "observations": int(len(joined))}
    log_a, log_b = np.log(joined.a), np.log(joined.b)
    hedge = float(np.cov(log_a, log_b, ddof=1)[0, 1] / max(np.var(log_b, ddof=1), 1e-12))
    spread = log_a - hedge * log_b
    mean, std = float(spread.mean()), float(spread.std(ddof=1))
    if not math.isfinite(std) or std <= 1e-10:
        return {"status": "degenerate_spread", "pair": [symbol_a, symbol_b]}
    z = float((spread.iloc[-1] - mean) / std)
    signal = "short_a_long_b" if z >= entry_z else "long_a_short_b" if z <= -entry_z else (
        "exit_or_neutral" if abs(z) <= exit_z else "watch")
    return {"status": "candidate" if signal in {"short_a_long_b", "long_a_short_b"} else "no_signal",
            "pair": [symbol_a, symbol_b], "signal": signal, "z_score": round(z, 4),
            "hedge_ratio": round(hedge, 6), "observations": int(len(joined)),
            "entry_z": entry_z, "exit_z": exit_z,
            "warning": "OLS spread z-score is not proof of cointegration or stationarity; paper/research only."}


def strategy_lab_report(frames, markets=None, max_pairs=20):
    frames = frames or {}
    markets = markets or {}
    symbols = [s for s, f in frames.items() if f is not None and len(f) >= 65]
    momentum = [momentum_candidate(frames[s], s) for s in symbols]
    grids = [adaptive_grid_plan(frames[s], s) for s in symbols[:12]]
    pairs = []
    grouped = {}
    for s in symbols:
        grouped.setdefault(markets.get(s, "unknown"), []).append(s)
    per_market_limit=max(1, max_pairs // max(len(grouped), 1))
    for market, members in grouped.items():
        market_count=0
        for i, a in enumerate(members):
            for b in members[i+1:]:
                result = pairs_reversion_candidate(frames[a], frames[b], a, b)
                if result.get("status") in {"candidate", "no_signal"}:
                    pairs.append({"market": market, **result})
                    market_count+=1
                if market_count >= per_market_limit or len(pairs) >= max_pairs:
                    break
            if market_count >= per_market_limit or len(pairs) >= max_pairs:
                break
        if len(pairs) >= max_pairs:
            break
    return {"status": "complete" if symbols else "insufficient_data",
            "symbols_analysed": len(symbols), "momentum_candidates": momentum,
            "pairs_candidates": pairs, "adaptive_grid_plans": grids,
            "policy": "Research only. New strategy families are not connected to automatic paper entries until separately backtested and approved."}
