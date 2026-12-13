#!/usr/bin/env python3
"""Read-only, chronological 1m-execution research for QUANTFORGE Paper strategies.

The training segment selects a configuration. The untouched chronological
holdout only evaluates that selected configuration; it never changes selection.
No broker, account, order, or Paper balance is accessed.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pandas as pd

REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
if str(REPOSITORY_ROOT) not in sys.path:
    sys.path.insert(0, str(REPOSITORY_ROOT))

from backend.market import MarketData
from backend.backtest import run_intrabar_backtest


STRATEGY_FILTERS = {
    "all": None,
    "trend": ["TREND_EMA_RSI"],
    "breakout": ["DONCHIAN_BREAKOUT"],
    "mean_reversion": ["MEAN_REVERSION_BB_RSI"],
    "momentum": ["MOMENTUM_ROC_EMA"],
}
TIMEFRAMES = {"1h": pd.Timedelta(hours=1), "4h": pd.Timedelta(hours=4),
              "1d": pd.Timedelta(days=1)}


def _fetch_history_pages(market_data, symbol, timeframe, start, end, max_bars=50000):
    """Fetch bounded CCXT history in advancing chunks; never invent missing bars."""
    chunks = []
    cursor = pd.Timestamp(start)
    end = pd.Timestamp(end)
    step = pd.Timedelta(minutes=1) if timeframe == "1m" else {
        "1h": pd.Timedelta(hours=1), "4h": pd.Timedelta(hours=4),
        "1d": pd.Timedelta(days=1),
    }[timeframe]
    for _ in range(100):
        frame = market_data.candles_since(
            symbol, "crypto", timeframe, since=cursor, until=end, max_bars=max_bars
        )
        if frame is None or frame.empty:
            break
        chunks.append(frame)
        next_cursor = pd.Timestamp(frame.index[-1]) + step
        if next_cursor <= cursor or next_cursor > end:
            break
        cursor = next_cursor
        if len(frame) < max_bars:
            # The provider may have exhausted its history. One final request
            # from the next timestamp distinguishes exhaustion from pagination.
            probe = market_data.candles_since(
                symbol, "crypto", timeframe, since=cursor, until=end, max_bars=60
            )
            if probe is None or probe.empty:
                break
            chunks.append(probe)
            cursor = pd.Timestamp(probe.index[-1]) + step
    if not chunks:
        raise RuntimeError(f"No {timeframe} history returned for {symbol}.")
    result = pd.concat(chunks).sort_index()
    result = result[~result.index.duplicated(keep="last")]
    result = result.loc[(result.index >= start) & (result.index <= end)]
    if result.empty:
        raise RuntimeError(f"No usable {timeframe} history returned for {symbol}.")
    result.attrs["provider"] = chunks[0].attrs.get("provider", "CCXT")
    return result


def _resample_hourly_to_4h(hourly, end):
    grouped = hourly.resample("4h", label="left", closed="left")
    result = grouped.agg({
        "open": "first", "high": "max", "low": "min",
        "close": "last", "volume": "sum",
    })
    counts = grouped["close"].count()
    current_bucket = pd.Timestamp(end).floor("4h")
    complete_buckets = counts == 4
    current_partial_bucket = (counts.index == current_bucket) & (counts >= 1)
    result = result.loc[complete_buckets | current_partial_bucket].dropna(
        subset=["open", "high", "low", "close"]
    )
    result.attrs["provider"] = f"{hourly.attrs.get('provider', 'CCXT')} (1h resampled to 4h)"
    return result


def fetch_history(market_data, symbol, timeframe, start, end, max_bars=50000):
    try:
        return _fetch_history_pages(market_data, symbol, timeframe, start, end, max_bars)
    except Exception as exc:
        if timeframe != "4h" or "unsupported granularity" not in str(exc).lower():
            raise
        hourly = _fetch_history_pages(market_data, symbol, "1h", start, end, max_bars)
        resampled = _resample_hourly_to_4h(hourly, end)
        if resampled.empty:
            raise RuntimeError("Hourly provider data could not form any complete 4h candles.") from exc
        return resampled


def training_score(metrics):
    """Pre-declared selection objective; holdout metrics are never an input."""
    if metrics["trades"] < 10:
        return None
    pf = metrics.get("profit_factor")
    if pf is None or not math.isfinite(float(pf)):
        return None
    # Net return less a 1:1 percentage-point penalty for maximum drawdown.
    # This is a ranking convention, not a promise or a profit-maximizing claim.
    return round(float(metrics["return_pct"]) - 100 * float(metrics["max_drawdown"]), 6)


def run(args):
    end = pd.Timestamp.now(tz="UTC").floor("min") - pd.Timedelta(minutes=1)
    start = end - pd.Timedelta(days=args.days)
    exchange_errors = []
    market_data = None
    minute = None
    selected_exchange = None
    for exchange_id in [item.strip().lower() for item in args.exchange.split(",") if item.strip()]:
        os.environ["CRYPTO_EXCHANGE"] = exchange_id
        candidate_market_data = MarketData()
        try:
            candidate_minute = fetch_history(candidate_market_data, args.symbol, "1m", start, end)
            candidate_minute = candidate_minute.loc[
                ~candidate_minute.index.duplicated(keep="last")
            ].sort_index()
            if (candidate_minute.index[0] > start + pd.Timedelta(minutes=5)
                    or candidate_minute.index[-1] < end - pd.Timedelta(minutes=5)):
                raise RuntimeError(
                    f"Provider returned only {len(candidate_minute)} 1m bars and did not cover the requested {args.days}-day window."
                )
            expected_minutes = pd.date_range(candidate_minute.index[0],
                                               candidate_minute.index[-1], freq="min")
            missing = expected_minutes.difference(candidate_minute.index)
            if len(missing):
                raise RuntimeError(
                    f"Minute tape has {len(missing)} missing bars; refusing to research on gaps."
                )
            market_data, minute, selected_exchange = (
                candidate_market_data, candidate_minute, exchange_id
            )
            break
        except Exception as exc:
            exchange_errors.append(f"{exchange_id}: {type(exc).__name__}: {exc}")
    if market_data is None or minute is None:
        raise RuntimeError("No exchange supplied complete historical 1m coverage. " + " | ".join(exchange_errors))

    reports = []
    for timeframe, duration in TIMEFRAMES.items():
        signal = fetch_history(market_data, args.symbol, timeframe, start, end)
        # Keep the current forming higher-timeframe candle as an execution
        # interval marker. Strategy functions drop that final row when creating
        # signals, while the 1m tape supervises the interval up to the latest minute.
        completed_boundary = end.floor(duration)
        signal = signal.loc[signal.index <= completed_boundary]
        signal = signal.loc[signal.index >= minute.index[0]]
        if signal.empty or pd.Timestamp(signal.index[-1]) != completed_boundary:
            raise RuntimeError(
                f"{timeframe} provider did not return the current forming candle required for synchronized 1m replay."
            )
        completed_bars = len(signal) - 1
        if completed_bars < 90:
            reports.append({
                "timeframe": timeframe, "status": "insufficient_history",
                "signal_bars": completed_bars, "required_minimum": 90,
                "note": "No strategy selected; the sample is too short for a meaningful chronological split.",
            })
            continue

        split = int(completed_bars * 0.70)
        holdout_bars = completed_bars - split
        if split < 63 or holdout_bars < 30:
            reports.append({
                "timeframe": timeframe, "status": "insufficient_train_or_holdout",
                "signal_bars": completed_bars, "training_bars": split,
                "holdout_bars": holdout_bars,
            })
            continue

        train_signal = signal.iloc[:split]
        train_end = pd.Timestamp(signal.index[split])
        train_minute = minute.loc[minute.index < train_end]
        configurations = []
        for filter_name, allowed in STRATEGY_FILTERS.items():
            for long_only in (True, False):
                for trailing in (True, False):
                    metrics = run_intrabar_backtest(
                        train_signal, train_minute, timeframe,
                        symbol=args.symbol, market="crypto",
                        fee_rate=args.fee_rate, spread_bps=args.spread_bps,
                        slippage_bps=args.slippage_bps, risk_fraction=args.risk_fraction,
                        long_only=long_only, allowed_strategies=allowed,
                        trailing_enabled=trailing,
                    )
                    configurations.append({
                        "id": f"{filter_name}|{'long_only' if long_only else 'long_short'}|"
                              f"{'trailing' if trailing else 'fixed_exit'}",
                        "strategy_filter": filter_name,
                        "long_only": long_only,
                        "trailing_enabled": trailing,
                        "training": metrics,
                        "training_score": training_score(metrics),
                    })

        eligible = [item for item in configurations if item["training_score"] is not None]
        eligible.sort(key=lambda item: item["training_score"], reverse=True)
        if not eligible:
            reports.append({
                "timeframe": timeframe, "status": "no_training_candidate",
                "signal_bars": completed_bars, "training_bars": split,
                "holdout_bars": holdout_bars,
                "configurations": configurations,
                "note": "No configuration produced at least 10 trades with a finite profit factor in training.",
            })
            continue

        # Selection is frozen before any holdout result is computed.
        selected = eligible[0]
        holdout = run_intrabar_backtest(
            signal, minute, timeframe, symbol=args.symbol, market="crypto",
            fee_rate=args.fee_rate, spread_bps=args.spread_bps,
            slippage_bps=args.slippage_bps, risk_fraction=args.risk_fraction,
            long_only=selected["long_only"],
            allowed_strategies=STRATEGY_FILTERS[selected["strategy_filter"]],
            trailing_enabled=selected["trailing_enabled"],
            evaluation_start=split,
        )
        validation = (
            "positive_out_of_sample"
            if holdout["trades"] >= 10 and holdout["return_pct"] > 0
               and (holdout["profit_factor"] or 0) > 1
            else "not_validated"
        )
        reports.append({
            "timeframe": timeframe, "status": "complete",
            "signal_bars": completed_bars, "training_bars": split,
            "holdout_bars": holdout_bars,
            "selected_on_training_only": selected["id"],
            "training_score": selected["training_score"],
            "training_metrics": selected["training"],
            "out_of_sample_metrics": holdout,
            "validation": validation,
            "all_configurations": configurations,
            "selection_policy": "Maximize training net return percentage minus 100 times training max drawdown; require >=10 training trades and finite profit factor. No holdout metric participates in selection.",
        })

    completed = [item for item in reports if item.get("status") == "complete"]
    # Compare timeframe winners using training scores only. The holdout remains
    # sealed until the global training winner has been frozen.
    global_winner = max(completed, key=lambda item: item["training_score"]) if completed else None
    global_validation = (global_winner.get("validation") if global_winner else None)
    global_selection = ({
        "timeframe": global_winner["timeframe"],
        "configuration": global_winner["selected_on_training_only"],
        "training_score": global_winner["training_score"],
        "validation": global_validation,
        "training_metrics": global_winner["training_metrics"],
        "untouched_out_of_sample_metrics": global_winner["out_of_sample_metrics"],
        "selection_basis": "Training score only. Out-of-sample metrics were not used to select the winner.",
    } if global_winner else None)
    report = {
        "created_at": datetime.now(timezone.utc).isoformat(),
        "mode": "read-only research; paper-only; no orders or account access",
        "symbol": args.symbol, "market": "crypto", "exchange": selected_exchange,
        "data_provider": minute.attrs.get("provider", "CCXT"),
        "requested_days": args.days,
        "minute_bars": len(minute),
        "minute_start": str(minute.index[0]), "minute_end": str(minute.index[-1]),
        "minute_gaps": len(missing),
        "cost_assumptions": {
            "fee_rate_per_side": args.fee_rate,
            "spread_bps": args.spread_bps,
            "slippage_bps": args.slippage_bps,
            "risk_fraction": args.risk_fraction,
            "max_daily_loss": 0.03, "max_drawdown": 0.10,
        },
        "timeframe_results": reports,
        "global_selection": global_selection,
        "overall_conclusion": (
            f"The global training-only winner is {global_selection['timeframe']} / "
            f"{global_selection['configuration']} and passed the predeclared holdout checks."
            if global_validation == "positive_out_of_sample" else
            "No global training-selected configuration passed the predeclared out-of-sample checks. Keep the existing strategy and risk limits unchanged."
        ),
        "promotion": "None. Research does not alter live/Paper routing or risk limits.",
    }
    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, indent=2, default=str), encoding="utf-8")
    print(json.dumps({
        "output": str(output), "minute_bars": len(minute),
        "timeframes": [{
            "timeframe": item["timeframe"], "status": item["status"],
            "selected": item.get("selected_on_training_only"),
            "validation": item.get("validation"),
            "training_return_pct": item.get("training_metrics", {}).get("return_pct"),
            "out_of_sample_return_pct": item.get("out_of_sample_metrics", {}).get("return_pct"),
        } for item in reports],
        "overall_conclusion": report["overall_conclusion"],
    }, indent=2))
    if not completed:
        raise RuntimeError("No timeframe produced a completed train/holdout research result.")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--exchange", default="binanceus,coinbaseexchange")
    parser.add_argument("--symbol", default="BTC/USDT")
    parser.add_argument("--days", type=int, default=180)
    parser.add_argument("--output", default="artifacts/strategy-research.json")
    parser.add_argument("--fee-rate", type=float, default=0.001)
    parser.add_argument("--spread-bps", type=float, default=2.0)
    parser.add_argument("--slippage-bps", type=float, default=3.0)
    parser.add_argument("--risk-fraction", type=float, default=0.005)
    args = parser.parse_args()
    if not 90 <= args.days <= 365:
        parser.error("--days must be between 90 and 365.")
    if not 0 < args.risk_fraction <= 0.1:
        parser.error("--risk-fraction must be greater than 0 and no more than 0.1.")
    run(args)


if __name__ == "__main__":
    main()
