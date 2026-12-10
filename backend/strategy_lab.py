"""Research-only strategy candidates. Nothing in this module submits or enables orders."""
from __future__ import annotations

import math
import numpy as np
import pandas as pd
from .advanced_research import (mean_reversion_research, breakout_research,
    cross_asset_momentum, cointegration_diagnostic)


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


def _performance_metrics(net_returns, positions):
    net_returns = pd.Series(net_returns).replace([np.inf, -np.inf], np.nan).fillna(0.0)
    positions = pd.Series(positions, index=net_returns.index).fillna(0.0)
    equity = (1.0 + net_returns).cumprod()
    peak = equity.cummax()
    drawdown = equity / peak - 1.0
    active = positions.ne(0)
    entries = active & ~active.shift(1, fill_value=False)
    return {
        "status": "complete", "observations": int(len(net_returns)),
        "total_return": round(float(equity.iloc[-1] - 1.0), 6),
        "max_drawdown": round(float(abs(drawdown.min())), 6),
        "bar_volatility": round(float(net_returns.std(ddof=1)), 6),
        "positive_bar_rate": round(float((net_returns > 0).mean()), 4),
        "trade_entries": int(entries.sum()),
        "turnover_units": round(float(positions.diff().abs().fillna(abs(positions.iloc[0])).sum()), 4),
        "net_of_estimated_costs": True,
    }


def backtest_momentum_candidate(frame, symbol, fee_rate=0.001,
                                spread_bps=2.0, slippage_bps=3.0,
                                lookback=20, threshold=0.025):
    data = _clean(frame)
    if data is None or len(data) < lookback + 60:
        return {"status": "insufficient_data", "symbol": symbol}
    close = data.close
    change = close.pct_change(lookback)
    ema_fast = close.ewm(span=20, adjust=False).mean()
    ema_slow = close.ewm(span=50, adjust=False).mean()
    signal = pd.Series(np.where((change >= threshold) & (ema_fast > ema_slow), 1.0,
                        np.where((change <= -threshold) & (ema_fast < ema_slow), -1.0, 0.0)),
                       index=data.index)
    position = signal.shift(1).fillna(0.0)
    bar_return = close.pct_change().fillna(0.0)
    turnover = position.diff().abs().fillna(position.abs())
    cost_per_turnover = max(0.0, fee_rate) + (max(0.0, spread_bps) / 2 + max(0.0, slippage_bps)) / 10000
    net = position * bar_return - turnover * cost_per_turnover
    return {"symbol": symbol, "strategy": "momentum_20_ema", **_performance_metrics(net, position),
            "cost_assumptions": {"fee_rate": fee_rate, "spread_bps": spread_bps,
                                 "slippage_bps": slippage_bps},
            "warning": "Chronological OHLCV research backtest with next-bar signal execution; not an exchange fill or live strategy."}


def backtest_pairs_reversion(frame_a, frame_b, symbol_a, symbol_b,
                             fee_rate=0.001, spread_bps=2.0,
                             slippage_bps=3.0, lookback=120,
                             entry_z=2.0, exit_z=0.5):
    a, b = _clean(frame_a), _clean(frame_b)
    if a is None or b is None:
        return {"status": "insufficient_data", "pair": [symbol_a, symbol_b]}
    joined = pd.concat([a.close.rename("a"), b.close.rename("b")], axis=1, join="inner").dropna()
    if len(joined) < max(lookback, 100):
        return {"status": "insufficient_aligned_data", "pair": [symbol_a, symbol_b]}
    log_a, log_b = np.log(joined.a), np.log(joined.b)
    hedge_window=max(40,lookback//2)
    z_window=max(40,lookback//2)
    covariance = log_a.rolling(hedge_window).cov(log_b)
    variance = log_b.rolling(hedge_window).var().replace(0, np.nan)
    beta = covariance / variance
    spread = log_a - beta * log_b
    mean = spread.rolling(z_window).mean()
    std = spread.rolling(z_window).std(ddof=1).replace(0, np.nan)
    z = (spread - mean) / std
    raw_positions = []
    state = 0.0
    for value in z:
        if not math.isfinite(float(value)):
            raw_positions.append(0.0)
            continue
        if state == 0:
            if value >= entry_z:
                state = -1.0
            elif value <= -entry_z:
                state = 1.0
        elif state > 0 and value >= -exit_z:
            state = 0.0
        elif state < 0 and value <= exit_z:
            state = 0.0
        raw_positions.append(state)
    position = pd.Series(raw_positions, index=joined.index).shift(1).fillna(0.0)
    beta_lag = beta.shift(1)
    spread_return = log_a.diff() - beta_lag * log_b.diff()
    turnover = position.diff().abs().fillna(position.abs())
    per_leg_cost = max(0.0, fee_rate) + (max(0.0, spread_bps) / 2 + max(0.0, slippage_bps)) / 10000
    net = position * spread_return - turnover * 2 * per_leg_cost
    result = _performance_metrics(net, position)
    return {"pair": [symbol_a, symbol_b], "strategy": "pairs_reversion_rolling_ols",
            **result, "hedge_ratio_latest": round(float(beta.dropna().iloc[-1]), 6)
                if beta.notna().any() else None,
            "cost_assumptions": {"fee_rate_per_leg": fee_rate, "spread_bps_per_leg": spread_bps,
                                 "slippage_bps_per_leg": slippage_bps},
            "warning": "Rolling OLS spread research backtest; no formal cointegration test, borrow costs, funding or guaranteed synchronized fills."}


def strategy_lab_report(frames, markets=None, max_pairs=20, fee_rate=0.001, spread_bps=2.0, slippage_bps=3.0):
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
    momentum_backtests=[backtest_momentum_candidate(frames[s],s,fee_rate,spread_bps,slippage_bps)
                        for s in symbols[:12]]
    pair_backtests=[backtest_pairs_reversion(frames[item["pair"][0]],frames[item["pair"][1]],
        item["pair"][0],item["pair"][1],fee_rate,spread_bps,slippage_bps)
        for item in pairs[:6]]
    mean_reversion=[mean_reversion_research(frames[s],s,fee_rate,spread_bps,slippage_bps)
                    for s in symbols[:12]]
    breakout=[breakout_research(frames[s],s,fee_rate,spread_bps,slippage_bps)
              for s in symbols[:12]]
    cointegration=[cointegration_diagnostic(frames[item["pair"][0]],frames[item["pair"][1]],
        item["pair"][0],item["pair"][1]) for item in pairs[:6]]
    cross_sectional=cross_asset_momentum(frames,markets,lookback=20,limit=20)
    return {"status": "complete" if symbols else "insufficient_data",
            "symbols_analysed": len(symbols), "momentum_candidates": momentum,
            "pairs_candidates": pairs, "adaptive_grid_plans": grids,
            "cross_asset_momentum":cross_sectional,
            "cointegration_tests":cointegration,
            "advanced_candidates":{"mean_reversion":mean_reversion,"breakout":breakout},
            "backtests":{"momentum":momentum_backtests,"pairs":pair_backtests,
                         "mean_reversion":mean_reversion,"breakout":breakout},
            "policy": "Research only. Mean-reversion, breakout, pairs, momentum and grid outputs are not connected to automatic entries. Cointegration diagnostics are sample-sensitive."}
