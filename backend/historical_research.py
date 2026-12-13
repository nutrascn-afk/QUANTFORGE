"""Ten-year, multi-market historical research runner (daily bars, paper-only).

This is an explicitly user-triggered research job. It does not touch the live paper
broker, positions, balances, strategy settings, or execution switches.
"""
from __future__ import annotations

import math
import threading
import uuid
from datetime import datetime, timezone

import pandas as pd

from .backtest import run_backtest
from .config import settings

START_DATE = "2016-12-13"
END_DATE = "2026-12-14"  # Yahoo end is exclusive.
UNIVERSE = {
    "crypto": ("BTC/USD", "ETH/USD", "SOL/USD", "BNB/USD", "XRP/USD",
               "ADA/USD", "DOGE/USD", "AVAX/USD", "LINK/USD", "LTC/USD"),
    "forex": ("EURUSD=X", "GBPUSD=X", "USDJPY=X", "AUDUSD=X", "USDCAD=X",
              "USDCHF=X", "NZDUSD=X", "EURGBP=X", "EURJPY=X", "GBPJPY=X"),
    "stock": ("AAPL", "MSFT", "NVDA", "AMZN", "GOOGL", "META", "TSLA",
              "JPM", "NFLX", "AMD"),
    "etf": ("SPY", "QQQ", "IWM", "DIA", "VTI", "VOO", "EFA", "GLD", "TLT", "XLF"),
    "commodity": ("GC=F", "SI=F", "CL=F", "NG=F", "HG=F", "ZC=F", "ZW=F", "KC=F"),
    "index": ("^GSPC", "^DJI", "^IXIC", "^RUT", "^FTSE", "^GDAXI", "^FCHI", "^N225"),
}
JOBS = {}
_JOBS_LOCK = threading.RLock()


def _yahoo_symbol(symbol, market):
    if market == "crypto" and symbol.endswith("/USD"):
        return symbol.replace("/", "-")
    return symbol


def _fetch_daily(symbol, market, start=START_DATE, end=END_DATE):
    import yfinance as yf

    ticker = yf.Ticker(_yahoo_symbol(symbol, market))
    frame = ticker.history(start=start, end=end, interval="1d",
                           auto_adjust=True, actions=False, raise_errors=True)
    if frame is None or frame.empty:
        raise ValueError("No daily historical data returned by Yahoo Finance.")
    frame = frame.rename(columns={str(c).lower().replace(" ", "_"): c for c in frame.columns})
    # The rename above maps lower-case names to originals; normalize explicitly.
    frame.columns = [str(c).lower().replace(" ", "_") for c in frame.columns]
    required = ["open", "high", "low", "close", "volume"]
    if not set(required).issubset(frame.columns):
        raise ValueError("Provider response is missing OHLCV columns.")
    frame = frame[required].copy()
    frame.index = pd.to_datetime(frame.index, utc=True)
    frame = frame[~frame.index.duplicated(keep="last")].sort_index()
    frame = frame.replace([float("inf"), float("-inf")], float("nan")).dropna()
    frame.attrs["provider"] = "Yahoo Finance"
    return frame


def _metric(value, digits=4):
    try:
        number = float(value)
        return round(number, digits) if math.isfinite(number) else None
    except (TypeError, ValueError, OverflowError):
        return None


def _run_job(job_id, initial_balance):
    with _JOBS_LOCK:
        job = JOBS[job_id]
        job.update(status="running", started_at=datetime.now(timezone.utc).isoformat())
    assets = []
    curves = []
    price_curves = []
    errors = []
    universe_count = sum(len(items) for items in UNIVERSE.values())
    per_asset_capital = float(initial_balance) / universe_count

    for market, symbols in UNIVERSE.items():
        for symbol in symbols:
            try:
                frame = _fetch_daily(symbol, market)
                if len(frame) < 100:
                    raise ValueError(f"Only {len(frame)} daily bars; at least 100 required.")
                result = run_backtest(
                    frame, initial_balance=per_asset_capital,
                    fee_rate=settings.fee_rate,
                    spread_bps=settings.spread_bps,
                    slippage_bps=settings.slippage_bps,
                    risk_fraction=settings.risk_per_trade,
                    max_exposure=settings.max_exposure,
                    max_daily_loss=settings.max_daily_loss,
                    max_drawdown=settings.max_drawdown,
                    symbol=symbol,
                )
                curve = pd.Series(result["equity_curve"], index=frame.index[-len(result["equity_curve"]):],
                                  dtype=float, name=symbol)
                if curve.empty:
                    raise ValueError("Backtest produced an empty equity curve.")
                curves.append(curve)
                price_curves.append((frame["close"] / float(frame["close"].iloc[0]) * per_asset_capital).rename(symbol))
                assets.append({
                    "market": market, "symbol": symbol, "status": "complete",
                    "provider": frame.attrs.get("provider", "unknown"),
                    "first_bar": frame.index[0].isoformat(),
                    "last_bar": frame.index[-1].isoformat(),
                    "bars": int(len(frame)),
                    "return_pct": result["return_pct"],
                    "buy_hold_return_pct": result["buy_hold_return_pct"],
                    "trades": result["trades"], "win_rate": result["win_rate"],
                    "profit_factor": result["profit_factor"],
                    "expectancy": result["expectancy"],
                    "max_drawdown": result["max_drawdown"],
                    "sharpe_per_bar": result["sharpe_per_bar"],
                    "sortino_per_bar": result["sortino_per_bar"],
                    "fees": result["total_fees"],
                    "equity_curve": result["equity_curve"],
                    "trade_log": result["trade_log"],
                    "cost_assumptions": result["cost_assumptions"],
                })
            except Exception as exc:
                errors.append({"market": market, "symbol": symbol,
                               "error": str(exc)[:240]})
                assets.append({"market": market, "symbol": symbol,
                               "status": "unavailable", "error": str(exc)[:240]})
            with _JOBS_LOCK:
                JOBS[job_id]["progress"] = len(assets)
                JOBS[job_id]["progress_pct"] = round(len(assets) / universe_count * 100, 1)
                JOBS[job_id]["completed_assets"] = sum(x["status"] == "complete" for x in assets)
                JOBS[job_id]["failed_assets"] = len(errors)

    if not curves:
        raise RuntimeError("No asset had enough valid historical data to backtest.")

    # Equal-weight, buy-and-hold capital allocation across assets with valid data.
    # Failed assets remain cash; weights are not silently redistributed.
    allocation = float(initial_balance) / universe_count
    equity_frames = []
    benchmark_frames = []
    successful_assets = [a for a in assets if a["status"] == "complete"]
    common_index = pd.DatetimeIndex(sorted(set().union(*(set(curve.index) for curve in curves))))
    for asset, curve, prices in zip(successful_assets, curves, price_curves):
        equity_frames.append(curve.reindex(common_index).ffill().fillna(per_asset_capital).rename(asset["symbol"]))
        benchmark_frames.append(prices.reindex(common_index).ffill().fillna(per_asset_capital).rename(asset["symbol"]))
    # Unavailable symbols keep their allocation in cash for the full sample.
    cash_for_unavailable = per_asset_capital * (universe_count - len(curves))
    equity = pd.concat(equity_frames, axis=1).sum(axis=1) + cash_for_unavailable
    benchmark = pd.concat(benchmark_frames, axis=1).sum(axis=1) + cash_for_unavailable
    # Retain monthly points for a compact response and graph.
    monthly = equity.resample("ME").last().dropna()
    # Include the latest partial month so the report ends on the requested as-of date.
    if len(equity) and (monthly.empty or monthly.index[-1] != equity.index[-1]):
        monthly.loc[equity.index[-1]] = equity.iloc[-1]
        monthly = monthly.sort_index()
    benchmark_monthly = benchmark.reindex(monthly.index, method="ffill")
    returns = monthly.pct_change().dropna()
    peak = monthly.cummax()
    drawdown = (peak - monthly) / peak.replace(0, float("nan"))
    trades = [trade for asset in assets if asset["status"] == "complete"
              for trade in asset["trade_log"]]
    wins = sum(max(float(t.get("pnl", 0)), 0) for t in trades)
    losses = abs(sum(min(float(t.get("pnl", 0)), 0) for t in trades))
    total_fees = sum(float(a.get("fees") or 0) for a in assets if a["status"] == "complete")
    by_market = {}
    for market in UNIVERSE:
        group = [a for a in assets if a["market"] == market and a["status"] == "complete"]
        by_market[market] = {
            "requested": len(UNIVERSE[market]), "tested": len(group),
            "failed": len(UNIVERSE[market]) - len(group),
            "average_return_pct": _metric(sum(a["return_pct"] for a in group) / len(group), 2) if group else None,
            "trades": sum(a["trades"] for a in group),
        }
    report = {
        "status": "complete" if not errors else "partial",
        "period": {"start": START_DATE, "end": "2026-12-13",
                   "interval": "1d", "timezone": "UTC"},
        "mode": "historical_paper_replay",
        "universe": {"markets": len(UNIVERSE), "requested_assets": universe_count,
                     "tested_assets": len(curves), "failed_assets": len(errors),
                     "allocation": "Equal initial capital per configured symbol; failed symbols remain in cash."},
        "portfolio": {
            "initial_balance": round(float(initial_balance), 2),
            "interpretation": "Synthetic equal-allocation research index only; not an executable multi-asset account or a broker-reproducible portfolio.",
            "final_equity": _metric(monthly.iloc[-1], 2),
            "return_pct": _metric((monthly.iloc[-1] / initial_balance - 1) * 100, 2),
            "buy_hold_return_pct": _metric((benchmark_monthly.iloc[-1] / initial_balance - 1) * 100, 2),
            "max_drawdown": _metric(drawdown.max(), 4),
            "monthly_sharpe": _metric((returns.mean() / returns.std(ddof=1) * math.sqrt(12))
                                      if len(returns) > 1 and returns.std(ddof=1) > 0 else None),
            "trades": len(trades),
            "win_rate": _metric(sum(float(t.get("pnl", 0)) > 0 for t in trades) / len(trades), 4) if trades else 0,
            "profit_factor": _metric(wins / losses) if losses > 0 else None,
            "total_fees": _metric(total_fees, 2),
        },
        "equity_curve": [{"date": idx.date().isoformat(), "equity": _metric(value, 2),
                          "benchmark": _metric(benchmark_monthly.loc[idx], 2),
                          "drawdown_pct": _metric(drawdown.loc[idx] * 100, 2)}
                         for idx, value in monthly.items()],
        "by_market": by_market,
        "assets": [{k: v for k, v in a.items() if k not in {"equity_curve", "trade_log"}}
                   for a in assets],
        "trade_log": [{**trade, "market": asset["market"]}
                       for asset in assets if asset["status"] == "complete"
                       for trade in asset["trade_log"]],
        "errors": errors,
        "methodology": {
            "strategy": "QUANTFORGE shared live strategy ensemble and risk controls",
            "timeframe": "daily OHLCV",
            "costs": {"fee_rate_per_side": settings.fee_rate,
                      "spread_bps_per_side": settings.spread_bps,
                      "slippage_bps_per_side": settings.slippage_bps},
            "capital": "Equal initial allocation across all 56 configured symbols; unavailable assets remain uninvested cash.",
            "corporate_actions": "Yahoo auto-adjusted daily OHLC; adjusted prices include provider corporate-action adjustments.",
            "limitations": [
                "Current watchlist only; not the complete historical global market or delisted-asset universe.",
                "Yahoo Finance coverage and symbol histories vary; unavailable assets are reported, not imputed.",
                "Daily OHLC cannot determine intraday event ordering; backtest uses conservative stop-first handling.",
                "No historical point-in-time universe, delisted securities, borrow availability, or market impact data.",
                "FX quote-currency conversion and futures/index contract multipliers are not modeled; the combined curve is synthetic and must not be interpreted as executable account P&L.",
                "No optimization on this test period; results are descriptive and not an investable performance claim."
            ],
        },
    }
    with _JOBS_LOCK:
        JOBS[job_id].update(status=report["status"], completed_at=datetime.now(timezone.utc).isoformat(),
                            report=report, progress=universe_count, progress_pct=100.0)


def start_historical_job(initial_balance=10000):
    with _JOBS_LOCK:
        active = next((key for key, value in JOBS.items()
                       if value.get("status") in {"queued", "running"}), None)
        if active:
            return {"job_id": active, "status": JOBS[active]["status"], "existing": True}
        job_id = uuid.uuid4().hex
        JOBS[job_id] = {"job_id": job_id, "status": "queued", "progress": 0,
                        "progress_pct": 0.0, "total_assets": sum(map(len, UNIVERSE.values())),
                        "created_at": datetime.now(timezone.utc).isoformat()}
    thread = threading.Thread(target=_run_guarded, args=(job_id, initial_balance), daemon=True,
                              name="quantforge-historical-research")
    thread.start()
    return {"job_id": job_id, "status": "queued", "existing": False}


def _run_guarded(job_id, initial_balance):
    try:
        _run_job(job_id, initial_balance)
    except Exception as exc:
        with _JOBS_LOCK:
            JOBS[job_id].update(status="failed", error=str(exc)[:500],
                                completed_at=datetime.now(timezone.utc).isoformat())


def historical_job_status(job_id):
    with _JOBS_LOCK:
        job = JOBS.get(job_id)
        if not job:
            return None
        return dict(job)


def historical_universe():
    return {market: list(symbols) for market, symbols in UNIVERSE.items()}
