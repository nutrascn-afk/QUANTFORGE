"""Advanced, research-only strategy diagnostics and historical execution replay."""
from __future__ import annotations

import math
import numpy as np
import pandas as pd


def _clean(frame, minimum=80):
    if frame is None or len(frame) < minimum or not {"close", "high", "low", "volume"}.issubset(frame.columns):
        return None
    data = frame.iloc[:-1].copy() if len(frame) > 1 else frame.copy()
    for col in ("close", "high", "low", "volume"):
        data[col] = pd.to_numeric(data[col], errors="coerce")
    data = data.replace([np.inf, -np.inf], np.nan).dropna(subset=["close", "high", "low"])
    return data if len(data) >= minimum - 1 else None


def _rsi(close, window=14):
    delta = close.diff()
    gain = delta.clip(lower=0).ewm(alpha=1/window, adjust=False, min_periods=window).mean()
    loss = (-delta.clip(upper=0)).ewm(alpha=1/window, adjust=False, min_periods=window).mean()
    rs = gain / loss.replace(0, np.nan)
    return 100 - 100 / (1 + rs)


def mean_reversion_signals(frame, lookback=30, entry_z=2.0, exit_z=0.4):
    data = _clean(frame, max(lookback + 30, 80))
    if data is None:
        return None
    close = data.close
    mean = close.rolling(lookback).mean()
    std = close.rolling(lookback).std(ddof=1).replace(0, np.nan)
    z = (close - mean) / std
    rsi = _rsi(close)
    state = 0.0
    positions = []
    for z_value, rsi_value in zip(z, rsi):
        if not (math.isfinite(float(z_value)) and math.isfinite(float(rsi_value))):
            positions.append(0.0)
            continue
        if state == 0:
            if z_value <= -entry_z and rsi_value <= 35:
                state = 1.0
            elif z_value >= entry_z and rsi_value >= 65:
                state = -1.0
        elif state > 0 and (z_value >= -exit_z or rsi_value >= 55):
            state = 0.0
        elif state < 0 and (z_value <= exit_z or rsi_value <= 45):
            state = 0.0
        positions.append(state)
    return pd.Series(positions, index=data.index), z, rsi


def breakout_signals(frame, entry_window=20, exit_window=10, volume_multiple=1.1):
    data = _clean(frame, max(entry_window + 30, 80))
    if data is None:
        return None
    close, high, low, volume = data.close, data.high, data.low, data.volume.fillna(0)
    prior_high = high.rolling(entry_window).max().shift(1)
    prior_low = low.rolling(entry_window).min().shift(1)
    exit_high = high.rolling(exit_window).max().shift(1)
    exit_low = low.rolling(exit_window).min().shift(1)
    median_volume = volume.rolling(20).median().shift(1).replace(0, np.nan)
    volume_ratio = volume / median_volume
    state = 0.0
    positions = []
    for i in range(len(data)):
        values = (close.iloc[i], prior_high.iloc[i], prior_low.iloc[i],
                  exit_high.iloc[i], exit_low.iloc[i], volume_ratio.iloc[i])
        if not all(math.isfinite(float(v)) for v in values):
            positions.append(0.0)
            continue
        px, upper, lower, exit_upper, exit_lower, vol_ratio = values
        if state == 0:
            if px > upper and vol_ratio >= volume_multiple:
                state = 1.0
            elif px < lower and vol_ratio >= volume_multiple:
                state = -1.0
        elif state > 0 and px < exit_lower:
            state = 0.0
        elif state < 0 and px > exit_upper:
            state = 0.0
        positions.append(state)
    return pd.Series(positions, index=data.index), volume_ratio


def _metrics(frame, positions, fee_rate, spread_bps, slippage_bps, name):
    close = frame.close
    position = positions.reindex(close.index).fillna(0.0).shift(1).fillna(0.0)
    returns = close.pct_change().fillna(0.0)
    turnover = position.diff().abs().fillna(position.abs())
    cost = max(0.0, fee_rate) + (max(0.0, spread_bps) / 2 + max(0.0, slippage_bps)) / 10000
    net = position * returns - turnover * cost
    equity = (1 + net).cumprod()
    drawdown = equity / equity.cummax() - 1
    active = position.ne(0)
    entries = active & ~active.shift(1, fill_value=False)
    std = float(net.std(ddof=1)) if len(net) > 1 else 0.0
    gains = float(net[net > 0].sum())
    losses = abs(float(net[net < 0].sum()))
    return {
        "status": "complete", "strategy": name, "observations": int(len(net)),
        "total_return": round(float(equity.iloc[-1] - 1), 6),
        "max_drawdown": round(float(abs(drawdown.min())), 6),
        "bar_sharpe": round(float(net.mean() / std), 4) if std > 1e-12 else None,
        "profit_factor": round(gains / losses, 4) if losses > 1e-12 else None,
        "positive_bar_rate": round(float((net > 0).mean()), 4),
        "trade_entries": int(entries.sum()),
        "exposure_pct": round(float(active.mean()), 4),
        "net_of_estimated_costs": True,
        "cost_assumptions": {"fee_rate": fee_rate, "spread_bps": spread_bps, "slippage_bps": slippage_bps},
        "warning": "Chronological OHLCV research with next-bar signal execution; bar Sharpe is not annualized and fills are estimates."
    }


def mean_reversion_research(frame, symbol, fee_rate=0.001, spread_bps=2.0, slippage_bps=3.0):
    data = _clean(frame, 100)
    signals = mean_reversion_signals(frame)
    if data is None or signals is None:
        return {"status": "insufficient_data", "symbol": symbol}
    positions, z, rsi = signals
    latest_position = float(positions.iloc[-1])
    result = _metrics(data, positions, fee_rate, spread_bps, slippage_bps, "mean_reversion_zscore_rsi")
    return {"symbol": symbol, "candidate": "mean_reversion_zscore_rsi",
            "signal": "long" if latest_position > 0 else "short" if latest_position < 0 else "flat",
            "latest_z_score": round(float(z.iloc[-1]), 4) if math.isfinite(float(z.iloc[-1])) else None,
            "latest_rsi": round(float(rsi.iloc[-1]), 2) if math.isfinite(float(rsi.iloc[-1])) else None,
            **result, "research_only": True}


def breakout_research(frame, symbol, fee_rate=0.001, spread_bps=2.0, slippage_bps=3.0):
    data = _clean(frame, 100)
    signals = breakout_signals(frame)
    if data is None or signals is None:
        return {"status": "insufficient_data", "symbol": symbol}
    positions, volume_ratio = signals
    latest_position = float(positions.iloc[-1])
    result = _metrics(data, positions, fee_rate, spread_bps, slippage_bps, "donchian_breakout_volume")
    latest_volume = float(volume_ratio.iloc[-1]) if math.isfinite(float(volume_ratio.iloc[-1])) else None
    return {"symbol": symbol, "candidate": "donchian_breakout_volume",
            "signal": "long" if latest_position > 0 else "short" if latest_position < 0 else "flat",
            "latest_volume_ratio": round(latest_volume, 3) if latest_volume is not None else None,
            **result, "research_only": True}


def cross_asset_momentum(frames, markets=None, lookback=20, limit=20):
    markets = markets or {}
    rows = []
    for symbol, frame in (frames or {}).items():
        data = _clean(frame, lookback + 30)
        if data is None or len(data) <= lookback:
            continue
        close = data.close
        momentum = float(close.iloc[-1] / close.iloc[-lookback-1] - 1)
        vol = float(close.pct_change().tail(lookback).std(ddof=1))
        if not math.isfinite(momentum) or not math.isfinite(vol):
            continue
        score = momentum / max(vol, 1e-8)
        rows.append({"symbol": symbol, "market": markets.get(symbol, "unknown"),
                     "return_pct": round(momentum, 6), "volatility": round(vol, 6),
                     "risk_adjusted_score": round(score, 4),
                     "direction": "long_bias" if momentum > 0 else "short_bias" if momentum < 0 else "neutral"})
    rows.sort(key=lambda item: item["risk_adjusted_score"], reverse=True)
    return {"status": "complete" if rows else "insufficient_data",
            "lookback_bars": lookback, "ranking": rows[:max(1, min(limit, 50))],
            "warning": "Cross-asset ranking is descriptive only; it is not a portfolio optimizer or an order instruction."}


def cointegration_diagnostic(frame_a, frame_b, symbol_a, symbol_b, significance=0.05):
    a, b = _clean(frame_a, 100), _clean(frame_b, 100)
    if a is None or b is None:
        return {"status": "insufficient_data", "pair": [symbol_a, symbol_b]}
    joined = pd.concat([a.close.rename("a"), b.close.rename("b")], axis=1, join="inner").dropna()
    if len(joined) < 100 or (joined <= 0).any().any():
        return {"status": "insufficient_aligned_data", "pair": [symbol_a, symbol_b],
                "observations": int(len(joined))}
    try:
        from statsmodels.tsa.stattools import coint
        log_a, log_b = np.log(joined.a), np.log(joined.b)
        statistic, p_value, critical = coint(log_a, log_b, trend="c", autolag="aic")
        hedge = float(np.polyfit(log_b, log_a, 1)[0])
        return {"status": "cointegrated_candidate" if p_value < significance else "not_cointegrated",
                "pair": [symbol_a, symbol_b], "observations": int(len(joined)),
                "test": "Engle-Granger two-step ADF", "statistic": round(float(statistic), 4),
                "p_value": round(float(p_value), 6), "significance": significance,
                "hedge_ratio": round(hedge, 6),
                "critical_values": [round(float(x), 4) for x in critical],
                "warning": "A single historical Engle-Granger test is sample-sensitive and does not establish stable future cointegration; research only."}
    except Exception as exc:
        return {"status": "unavailable", "pair": [symbol_a, symbol_b],
                "error": type(exc).__name__, "warning": "Cointegration test unavailable; no statistical-arbitrage conclusion is made."}


def replay_execution(frame, side, quantity, order_type="market", limit_price=None,
                     spread_bps=2.0, slippage_bps=3.0, fee_rate=0.001,
                     max_participation=0.05):
    side, order_type = str(side).lower(), str(order_type).lower()
    quantity = float(quantity)
    if side not in {"buy", "sell"} or order_type not in {"market", "limit"}:
        raise ValueError("Invalid side or order_type.")
    if not math.isfinite(quantity) or quantity <= 0:
        raise ValueError("quantity must be positive and finite.")
    if order_type == "limit" and (limit_price is None or not math.isfinite(float(limit_price)) or float(limit_price) <= 0):
        raise ValueError("A positive limit_price is required for limit replay.")
    data = _clean(frame, 40)
    if data is None:
        return {"status": "insufficient_data", "fills": [], "filled_quantity": 0.0,
                "unfilled_quantity": quantity}
    remaining, fills = quantity, []
    direction = 1.0 if side == "buy" else -1.0
    participation_cap = max(0.001, min(float(max_participation), 0.25))
    for i in range(20, len(data)):
        bar = data.iloc[i]
        previous_volume = data.volume.iloc[max(0, i-20):i].median()
        if not math.isfinite(float(previous_volume)) or previous_volume <= 0:
            continue
        capacity = float(previous_volume) * participation_cap
        fill_qty = min(remaining, capacity)
        if fill_qty <= 1e-12:
            break
        mid = float(bar.close)
        if order_type == "limit":
            limit = float(limit_price)
            touched = float(bar.low) <= limit if side == "buy" else float(bar.high) >= limit
            if not touched:
                continue
            fill_price = min(limit, mid) if side == "buy" else max(limit, mid)
            spread_cost = slippage_cost = impact_cost = 0.0
        else:
            recent = data.close.iloc[max(0, i-20):i]
            returns = recent.pct_change().dropna()
            range_bps = float(((data.high.iloc[max(0, i-20):i] - data.low.iloc[max(0, i-20):i]) /
                               data.close.iloc[max(0, i-20):i].replace(0, np.nan)).median() * 10000)
            vol_bps = float(returns.std(ddof=1) * 10000) if len(returns) > 1 else 0.0
            participation = fill_qty / float(previous_volume)
            spread_cost = max(0.0, spread_bps) / 2
            slippage_cost = max(0.0, slippage_bps) + max(0.0, vol_bps) * math.sqrt(participation) * 0.25
            impact_cost = max(0.0, range_bps) * math.sqrt(participation) * 0.10
            fill_price = mid * (1 + direction * (spread_cost + slippage_cost + impact_cost) / 10000)
        fee = abs(fill_price * fill_qty) * max(0.0, fee_rate)
        fills.append({"timestamp": data.index[i].isoformat() if hasattr(data.index[i], "isoformat") else str(data.index[i]),
                      "quantity": round(fill_qty, 8), "price": round(fill_price, 8),
                      "fee": round(fee, 8), "reference_close": round(mid, 8)})
        remaining -= fill_qty
        if remaining <= 1e-12:
            remaining = 0.0
            break
    filled = quantity - remaining
    notional = sum(x["quantity"] * x["price"] for x in fills)
    fees = sum(x["fee"] for x in fills)
    average = notional / filled if filled > 0 else None
    reference_notional = sum(x["quantity"] * x["reference_close"] for x in fills)
    market_impact_cost = abs(notional - reference_notional) + fees
    return {"status": "unfilled" if filled <= 0 else "filled" if remaining <= 1e-12 else "partial",
            "side": side, "order_type": order_type, "requested_quantity": round(quantity, 8),
            "filled_quantity": round(filled, 8), "unfilled_quantity": round(remaining, 8),
            "average_fill_price": round(average, 8) if average is not None else None,
            "fees": round(fees, 8), "estimated_total_cost_vs_reference": round(market_impact_cost, 8),
            "fill_count": len(fills), "first_fill_at": fills[0]["timestamp"] if fills else None,
            "last_fill_at": fills[-1]["timestamp"] if fills else None, "fills": fills[-100:],
            "history_bars": int(len(data)), "participation_cap": participation_cap,
            "methodology": "Sequential replay over completed OHLCV bars with prior-20-bar median volume capacity, estimated variable spread/slippage/impact and fees.",
            "limitations": "Historical replay is not a market microstructure simulator: no queue position, hidden liquidity, routing, intrabar path or guaranteed fill; it uses OHLCV proxies and assumes the order was eligible throughout the replay window."}
