"""Portfolio-level historical risk analytics. Research only; never routes or sizes orders."""
from __future__ import annotations

import math
from itertools import combinations

import numpy as np
import pandas as pd


def _value(obj, key, default=None):
    return getattr(obj, key, obj.get(key, default) if isinstance(obj, dict) else default)


def portfolio_risk_report(positions, marks, frames, initial_balance, equity,
                          market_by_symbol=None, max_exposure=0.25,
                          max_drawdown_limit=0.10, peak_equity=None):
    positions = list(positions or [])
    marks = marks or {}
    frames = frames or {}
    market_by_symbol = market_by_symbol or {}
    initial_balance = max(float(initial_balance or 0), 0.0)
    equity = max(float(equity or 0), 0.0)
    peak_equity = max(float(peak_equity or equity), equity)
    if not positions:
        return {
            "status": "no_open_positions", "position_count": 0,
            "gross_exposure": 0.0, "net_exposure": 0.0,
            "gross_exposure_pct_equity": 0.0, "net_exposure_pct_equity": 0.0,
            "symbol_concentration_hhi": 0.0, "market_exposure": {},
            "historical_var_95": None, "historical_es_95": None,
            "historical_var_99": None, "historical_es_99": None,
            "observations": 0, "warnings": ["No open paper positions."]
        }

    rows = []
    for p in positions:
        symbol = str(_value(p, "symbol", ""))
        side = str(_value(p, "side", "long"))
        quantity = max(0.0, float(_value(p, "quantity", 0) or 0))
        entry = max(0.0, float(_value(p, "entry", 0) or 0))
        mark = max(0.0, float(marks.get(symbol, entry) or entry))
        signed = 1.0 if side == "long" else -1.0
        notional = mark * quantity
        rows.append({"symbol": symbol, "market": market_by_symbol.get(symbol, "unknown"),
                     "side": side, "notional": notional, "signed_notional": signed * notional})
    gross = sum(x["notional"] for x in rows)
    net = sum(x["signed_notional"] for x in rows)
    denominator = max(equity, 1.0)
    weights = [x["notional"] / max(gross, 1.0) for x in rows]
    hhi = sum(w * w for w in weights)
    by_market = {}
    for item in rows:
        key = item["market"]
        by_market[key] = by_market.get(key, 0.0) + item["notional"]
    by_market = {k: {"notional": round(v, 2), "pct_equity": round(v / denominator, 4)}
                 for k, v in sorted(by_market.items())}

    warnings = []
    if gross / denominator > max_exposure:
        warnings.append("Gross exposure exceeds configured max_exposure; check broker controls.")
    drawdown = max(0.0, (peak_equity - equity) / max(peak_equity, 1.0))
    if drawdown >= max_drawdown_limit:
        warnings.append("Portfolio drawdown is at or above the configured maximum drawdown.")
    if hhi >= 0.50:
        warnings.append("Portfolio is highly concentrated by position notional.")

    return_rows = {}
    bar_intervals = {}
    for item in rows:
        symbol = item["symbol"]
        frame = frames.get(symbol)
        if frame is None or len(frame) < 61 or "close" not in frame:
            continue
        try:
            delta = pd.DatetimeIndex(frame.index).to_series().diff().dropna().median()
            bar_intervals[symbol] = str(delta)
        except (TypeError,ValueError):
            bar_intervals[symbol] = "unknown"
        completed = frame.iloc[:-1] if len(frame) > 1 else frame
        close = pd.to_numeric(completed["close"], errors="coerce").dropna()
        returns = close.pct_change().replace([np.inf, -np.inf], np.nan).dropna().tail(250)
        if len(returns) >= 60:
            return_rows[symbol] = returns

    var_results = {"historical_var_95": None, "historical_es_95": None,
                   "historical_var_99": None, "historical_es_99": None,
                   "observations": 0, "correlation": [], "worst_one_bar_loss": None}
    if len(return_rows) == len(rows) and len(return_rows) >= 1:
        matrix = pd.concat(return_rows, axis=1, join="inner").dropna()
        if len(matrix) >= 60:
            portfolio_returns = pd.Series(0.0, index=matrix.index)
            for item in rows:
                exposure_weight = item["signed_notional"] / denominator
                portfolio_returns = portfolio_returns + matrix[item["symbol"]] * exposure_weight
            losses = -portfolio_returns.to_numpy(dtype=float)
            losses = losses[np.isfinite(losses)]
            if len(losses) >= 60:
                q95 = float(np.quantile(losses, 0.95))
                tail95 = losses[losses >= q95]
                var_results["historical_var_95"] = round(max(0.0, q95), 6)
                var_results["historical_es_95"] = round(max(0.0, float(tail95.mean()) if len(tail95) else q95), 6)
                if len(losses) >= 250:
                    q99 = float(np.quantile(losses, 0.99))
                    tail99 = losses[losses >= q99]
                    var_results["historical_var_99"] = round(max(0.0, q99), 6)
                    var_results["historical_es_99"] = round(max(0.0, float(tail99.mean()) if len(tail99) else q99), 6)
                var_results["observations"] = int(len(losses))
                var_results["worst_one_bar_loss"] = round(max(0.0,float(np.max(losses))),6)
                corr = matrix.corr()
                var_results["correlation"] = [
                    {"symbol_a": a, "symbol_b": b, "correlation": round(float(corr.loc[a, b]), 4)}
                    for a, b in combinations(corr.columns, 2)
                    if math.isfinite(float(corr.loc[a, b]))
                ][:45]
    if var_results["observations"] < 60:
        warnings.append("Historical VaR/ES unavailable: at least 60 aligned return observations for every open position are required.")
    elif var_results["observations"] < 250:
        warnings.append("99% VaR/ES unavailable: at least 250 aligned one-bar observations are required; 95% estimates are still limited-sample.")

    return {
        "status": "historical_risk" if var_results["observations"] >= 60 else "exposure_only",
        "position_count": len(rows),
        "gross_exposure": round(gross, 2), "net_exposure": round(net, 2),
        "gross_exposure_pct_equity": round(gross / denominator, 4),
        "net_exposure_pct_equity": round(net / denominator, 4),
        "symbol_concentration_hhi": round(hhi, 4),
        "largest_position_pct_gross": round(max(weights, default=0.0), 4),
        "market_exposure": by_market,
        "drawdown_pct_peak": round(drawdown, 4),
        "historical_var_95": var_results["historical_var_95"],
        "historical_es_95": var_results["historical_es_95"],
        "historical_var_99": var_results["historical_var_99"],
        "historical_es_99": var_results["historical_es_99"],
        "observations": var_results["observations"],
        "var_99_minimum_observations": 250,
        "worst_observed_one_bar_loss": var_results["worst_one_bar_loss"],
        "bar_intervals": bar_intervals,
        "return_horizon": "One source candle/bar. Asset bar intervals are listed separately; VaR is calculated only on aligned timestamps.",
        "pairwise_correlation": var_results["correlation"],
        "warnings": warnings,
        "methodology": "Historical mark-to-market return VaR/ES using current signed notionals and aligned OHLCV returns. One-bar horizon; descriptive only; excludes gaps, liquidity shocks, regime shifts and parameter uncertainty."
    }
