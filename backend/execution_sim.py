"""Conservative OHLCV-based paper execution estimates; never sends or queues orders."""
from __future__ import annotations

import math
import numpy as np

from .indicators import validate_ohlcv


def simulate_execution(frame, side, quantity, order_type="market", limit_price=None,
                       spread_bps=2.0, slippage_bps=3.0, fee_rate=0.001,
                       order_book=None, max_participation=0.05):
    side = str(side).lower()
    order_type = str(order_type).lower()
    quantity = float(quantity)
    if side not in {"buy", "sell"}:
        raise ValueError("side must be buy or sell.")
    if order_type not in {"market", "limit"}:
        raise ValueError("order_type must be market or limit.")
    if not math.isfinite(quantity) or quantity <= 0:
        raise ValueError("quantity must be positive and finite.")
    if order_type == "limit" and (limit_price is None or not math.isfinite(float(limit_price)) or float(limit_price) <= 0):
        raise ValueError("A positive limit_price is required for limit orders.")
    data = validate_ohlcv(frame)
    if len(data) < 30:
        return {"status": "insufficient_data", "filled_quantity": 0.0,
                "unfilled_quantity": quantity, "note": "At least 30 valid candles are required."}
    completed = data.iloc[:-1] if len(data) > 1 else data
    bar = completed.iloc[-1]
    mid = float(bar.close)
    volumes = completed.volume.tail(20).astype(float)
    median_volume = float(volumes.median())
    if not math.isfinite(median_volume) or median_volume <= 0:
        return {"status": "unavailable", "filled_quantity": 0.0,
                "unfilled_quantity": quantity, "note": "Recent traded volume is zero or unavailable."}
    capacity = median_volume * max(0.001, min(float(max_participation), 0.25))
    fill_quantity = min(quantity, capacity)
    unfilled = max(0.0, quantity - fill_quantity)
    participation = fill_quantity / median_volume
    ranges = ((completed.high - completed.low) / completed.close.replace(0, np.nan)).replace(
        [np.inf, -np.inf], np.nan).dropna().tail(20)
    returns = completed.close.pct_change().replace([np.inf, -np.inf], np.nan).dropna().tail(20)
    range_bps = float(ranges.median() * 10000) if len(ranges) else 0.0
    volatility_bps = float(returns.std(ddof=1) * 10000) if len(returns) > 1 else 0.0
    observed_spread = None
    if isinstance(order_book, dict):
        bids, asks = order_book.get("bids") or [], order_book.get("asks") or []
        if bids and asks:
            bid, ask = float(bids[0][0]), float(asks[0][0])
            if 0 < bid <= ask:
                observed_spread = (ask - bid) / ((ask + bid) / 2) * 10000
    estimated_spread_bps = max(0.0, observed_spread if observed_spread is not None
                                else max(float(spread_bps), range_bps * 0.10))
    fee_bps = max(0.0, float(fee_rate)) * 10000
    half_spread = estimated_spread_bps / 2
    slippage = max(0.0, float(slippage_bps)) + max(0.0, volatility_bps) * math.sqrt(participation) * 0.25
    impact = max(0.0, range_bps) * math.sqrt(participation) * 0.10
    touched = True
    if order_type == "limit":
        limit = float(limit_price)
        touched = float(bar.low) <= limit if side == "buy" else float(bar.high) >= limit
        if touched:
            # OHLCV cannot reveal queue position; assume a conservative capped fill at the limit.
            fill_price = min(limit, mid) if side == "buy" else max(limit, mid)
            spread_cost = slippage_cost = impact_cost = 0.0
        else:
            fill_quantity = 0.0
            unfilled = quantity
            fill_price = None
            spread_cost = slippage_cost = impact_cost = 0.0
    else:
        direction = 1.0 if side == "buy" else -1.0
        spread_cost, slippage_cost, impact_cost = half_spread, slippage, impact
        total_price_cost = spread_cost + slippage_cost + impact_cost
        fill_price = mid * (1 + direction * total_price_cost / 10000)
    if fill_price is None or fill_quantity <= 0:
        status = "unfilled"
        gross_cost = fee_cost = total_cost = 0.0
    else:
        status = "filled" if unfilled <= 1e-12 else "partial"
        gross_cost = abs(fill_price - mid) * fill_quantity
        fee_cost = abs(fill_price * fill_quantity) * max(0.0, float(fee_rate))
        total_cost = gross_cost + fee_cost
    return {
        "status": status, "symbol": str(completed.index[-1]) if completed.index is not None else None,
        "side": side, "order_type": order_type, "reference_price": round(mid, 8),
        "limit_touched": bool(touched) if order_type == "limit" else None,
        "fill_price": round(fill_price, 8) if fill_price is not None else None,
        "requested_quantity": round(quantity, 8), "filled_quantity": round(fill_quantity, 8),
        "unfilled_quantity": round(unfilled, 8), "median_bar_volume": round(median_volume, 8),
        "participation_rate": round(participation, 6), "estimated_spread_bps": round(estimated_spread_bps, 3),
        "estimated_slippage_bps": round(slippage_cost if order_type == "market" else 0.0, 3),
        "estimated_market_impact_bps": round(impact_cost if order_type == "market" else 0.0, 3),
        "fee_bps": round(fee_bps, 3), "estimated_total_cost": round(total_cost, 8),
        "estimated_total_cost_bps": round((total_cost / max(mid * fill_quantity, 1e-12)) * 10000, 3)
            if fill_quantity > 0 else 0.0,
        "data_as_of": completed.index[-1].isoformat() if hasattr(completed.index[-1], "isoformat") else str(completed.index[-1]),
        "methodology": "Conservative estimate from the last completed OHLCV candle, recent median volume and optional public top-of-book spread.",
        "limitations": "Not an exchange fill: no queue position, hidden liquidity, order routing, intrabar path, market impact calibration or guaranteed fill. Partial quantity is capped by a configurable fraction of median candle volume. No order is sent or stored as an open position."
    }
