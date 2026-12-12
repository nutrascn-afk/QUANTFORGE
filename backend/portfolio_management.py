"""Read-only portfolio capital allocation and stop-risk accounting for paper trading."""
from __future__ import annotations

import math


def _get(item, key, default=None):
    if isinstance(item, dict):
        return item.get(key, default)
    return getattr(item, key, default)


def _finite(value, default=None):
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return default
    return number if math.isfinite(number) else default


def build_portfolio_capital_report(
    positions,
    marks,
    equity,
    cash,
    initial_balance,
    max_exposure=0.25,
    market_by_symbol=None,
):
    """Summarize gross/net exposure, margin, concentration and stop-defined risk.

    Stop risk is a mark-independent distance-to-current-stop estimate. It is not
    a guaranteed maximum loss: gaps, slippage, liquidity and fees can increase it.
    """
    equity = _finite(equity)
    cash = _finite(cash)
    initial_balance = _finite(initial_balance)
    max_exposure = _finite(max_exposure)
    if (equity is None or equity <= 0 or cash is None or initial_balance is None
            or initial_balance <= 0 or max_exposure is None
            or not 0 < max_exposure < 1):
        return {
            "status": "invalid_data",
            "warnings": ["Capital report blocked: invalid equity, cash, initial balance or exposure limit."],
            "allocations": [],
            "by_market": {},
            "gross_exposure": None,
            "net_exposure": None,
            "exposure_headroom": None,
            "stop_risk_amount": None,
        }

    marks = marks or {}
    market_by_symbol = market_by_symbol or {}
    warnings = []
    rows = []
    for position in positions or []:
        symbol = str(_get(position, "symbol", "") or "").strip()
        side = str(_get(position, "side", "") or "").lower()
        quantity = _finite(_get(position, "quantity"))
        entry = _finite(_get(position, "entry"))
        stop = _finite(_get(position, "stop"))
        margin = _finite(_get(position, "margin"), 0.0)
        mark = _finite(marks.get(symbol), entry)
        if (not symbol or side not in ("long", "short") or quantity is None
                or quantity <= 0 or entry is None or entry <= 0 or stop is None
                or stop <= 0 or margin is None or margin < 0 or mark is None or mark <= 0):
            warnings.append("Skipped invalid position data in capital allocation report.")
            continue
        notional = mark * quantity
        stop_distance = max(0.0, entry - stop) if side == "long" else max(0.0, stop - entry)
        stop_risk = stop_distance * quantity
        signed = notional if side == "long" else -notional
        market = str(market_by_symbol.get(symbol, "unknown"))
        rows.append({
            "symbol": symbol,
            "market": market,
            "side": side,
            "quantity": round(quantity, 8),
            "mark": round(mark, 8),
            "notional": round(notional, 2),
            "pct_equity": round(notional / equity, 6),
            "pct_gross": 0.0,
            "margin": round(margin, 2),
            "stop_risk": round(stop_risk, 2),
            "stop_risk_pct_equity": round(stop_risk / equity, 6),
            "signed_notional": signed,
        })

    gross = sum(row["notional"] for row in rows)
    net = sum(row["signed_notional"] for row in rows)
    stop_risk = sum(row["stop_risk"] for row in rows)
    margin_used = sum(row["margin"] for row in rows)
    denominator = max(gross, 1e-12)
    for row in rows:
        row["pct_gross"] = round(row["notional"] / denominator, 6) if gross else 0.0
        row.pop("signed_notional", None)

    by_market = {}
    for row in rows:
        group = by_market.setdefault(row["market"], {"gross_exposure": 0.0, "positions": 0})
        group["gross_exposure"] += row["notional"]
        group["positions"] += 1
    by_market = {
        market: {
            "gross_exposure": round(item["gross_exposure"], 2),
            "pct_equity": round(item["gross_exposure"] / equity, 6),
            "positions": item["positions"],
        }
        for market, item in sorted(by_market.items())
    }

    weights = [row["notional"] / gross for row in rows] if gross > 0 else []
    hhi = sum(weight * weight for weight in weights)
    max_gross = equity * max_exposure
    headroom = max(0.0, max_gross - gross)
    utilization = gross / max_gross if max_gross > 0 else 0.0
    if gross > max_gross + 1e-8:
        warnings.append("Gross exposure is above the configured portfolio cap; new entries remain subject to broker rejection.")
    if hhi >= 0.50:
        warnings.append("Portfolio is highly concentrated in one symbol.")
    if cash < 0:
        warnings.append("Available cash is negative; review paper account accounting.")
    if not rows:
        warnings.append("No open paper positions; all gross exposure capacity is unused.")

    return {
        "status": "complete",
        "equity": round(equity, 2),
        "initial_balance": round(initial_balance, 2),
        "cash": round(cash, 2),
        "total_return_pct": round((equity / initial_balance - 1) * 100, 4),
        "gross_exposure": round(gross, 2),
        "net_exposure": round(net, 2),
        "gross_exposure_pct_equity": round(gross / equity, 6),
        "net_exposure_pct_equity": round(net / equity, 6),
        "max_gross_exposure": round(max_gross, 2),
        "exposure_headroom": round(headroom, 2),
        "exposure_utilization_pct": round(utilization * 100, 2),
        "margin_used": round(margin_used, 2),
        "margin_used_pct_equity": round(margin_used / equity, 6),
        "stop_risk_amount": round(stop_risk, 2),
        "stop_risk_pct_equity": round(stop_risk / equity, 6),
        "concentration_hhi": round(hhi, 6),
        "largest_position_pct_equity": round(max((row["pct_equity"] for row in rows), default=0.0), 6),
        "position_count": len(rows),
        "allocations": sorted(rows, key=lambda row: row["notional"], reverse=True),
        "by_market": by_market,
        "warnings": warnings,
        "methodology": "Current mark-to-market notional, current stop distance and 1x simulated margin. Stop risk is an estimate, not a guaranteed loss cap.",
    }
