"""Ten-year, multi-market historical research. Read-only data; never touches the paper broker."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from threading import RLock, Thread
import math
import traceback

import pandas as pd

from .backtest import run_backtest

START_DATE = "2016-12-13"
END_DATE = "2026-12-14"  # Yahoo end is exclusive.
TIMEFRAME = "1d"
JOB_LOCK = RLock()
JOB = {"status": "idle", "progress": 0, "total": 0, "completed": 0,
       "started_at": None, "finished_at": None, "result": None, "errors": []}


def _provider_symbol(symbol: str, market: str) -> str:
    if market == "crypto" and "/" in symbol:
        return symbol.replace("/", "-")
    return symbol


def _fetch_history(symbol: str, market: str):
    import yfinance as yf
    ticker = _provider_symbol(symbol, market)
    frame = yf.Ticker(ticker).history(
        start=START_DATE, end=END_DATE, interval="1d",
        auto_adjust=True, actions=False, repair=True,
    )
    if frame is None or frame.empty:
        raise ValueError("El proveedor no devolvió histórico diario.")
    frame = frame.rename(columns={str(c).lower(): str(c).lower() for c in frame.columns})
    required = {"open", "high", "low", "close"}
    if not required.issubset(frame.columns):
        raise ValueError("Histórico sin columnas OHLC completas.")
    if "volume" not in frame.columns:
        frame["volume"] = 0.0
    frame = frame[["open", "high", "low", "close", "volume"]].copy()
    frame.index = pd.to_datetime(frame.index, utc=True)
    frame = frame[~frame.index.duplicated(keep="last")].sort_index()
    frame = frame.replace([float("inf"), float("-inf")], float("nan")).dropna(subset=["open", "high", "low", "close"])
    frame = frame[(frame[["open", "high", "low", "close"]] > 0).all(axis=1)]
    if len(frame) < 120:
        raise ValueError(f"Histórico insuficiente: {len(frame)} velas diarias; mínimo 120.")
    frame.attrs["provider"] = "Yahoo Finance"
    return frame


def _curve_from_result(frame, result):
    values = result.get("_equity_curve") or []
    if len(values) != len(frame):
        raise ValueError("La curva de capital del motor no coincide con las fechas históricas.")
    return pd.Series(values, index=frame.index, dtype=float)


def _metrics(curve: pd.Series, annualization=252):
    clean = curve.dropna()
    if len(clean) < 2:
        return {}
    returns = clean.pct_change().dropna()
    years = max((clean.index[-1] - clean.index[0]).days / 365.25, 1 / 365.25)
    peak = clean.cummax()
    dd = (clean / peak) - 1
    total = (clean.iloc[-1] / clean.iloc[0] - 1) * 100
    cagr = ((clean.iloc[-1] / clean.iloc[0]) ** (1 / years) - 1) * 100 if clean.iloc[-1] > 0 else -100
    annualization = 365 if annualization == 365 else 252
    vol = returns.std(ddof=1) * math.sqrt(annualization) if len(returns) > 1 else 0
    sharpe = (returns.mean() * annualization / vol) if vol > 0 else None
    return {
        "start_equity": round(float(clean.iloc[0]), 2),
        "final_equity": round(float(clean.iloc[-1]), 2),
        "return_pct": round(float(total), 3),
        "cagr_pct": round(float(cagr), 3),
        "max_drawdown_pct": round(float(dd.min() * 100), 3),
        "annualized_volatility_pct": round(float(vol * 100), 3),
        "sharpe_daily": round(float(sharpe), 3) if sharpe is not None else None,
        "observations": int(len(clean)),
        "annualization_factor": annualization,
    }


def _run(universe, settings_snapshot):
    requested = [(market, symbol) for market, symbols in universe.items() for symbol in symbols]
    fetched, errors = {}, []
    with ThreadPoolExecutor(max_workers=4) as pool:
        futures = {pool.submit(_fetch_history, symbol, market): (market, symbol)
                   for market, symbol in requested}
        fetched_count = 0
        for future in as_completed(futures):
            market, symbol = futures[future]
            try:
                fetched[(market, symbol)] = future.result()
            except Exception as exc:
                errors.append({"market": market, "symbol": symbol, "stage": "data",
                               "error": str(exc)[:240]})
            fetched_count += 1
            with JOB_LOCK:
                JOB["progress"] = round(50 * fetched_count / max(len(requested), 1))
                JOB["completed"] = round(JOB["total"] * JOB["progress"] / 100)

    curves, oos_curves, oos_closes, asset_rows, trade_count = {}, {}, {}, [], 0
    processed_count = 0
    for market, symbol in requested:
        frame = fetched.get((market, symbol))
        if frame is None:
            failure = next((item for item in errors if item["market"] == market and item["symbol"] == symbol), {})
            asset_rows.append({"market": market, "symbol": symbol, "status": "error",
                               "error": failure.get("error", "Historical data unavailable.")})
            processed_count += 1
            with JOB_LOCK:
                JOB["progress"] = 50 + round(50 * processed_count / max(len(requested), 1))
                JOB["completed"] = round(JOB["total"] * JOB["progress"] / 100)
            continue
        try:
            common = {
                "initial_balance": settings_snapshot["initial_balance"],
                "fee_rate": settings_snapshot["fee_rate"],
                "spread_bps": settings_snapshot["spread_bps"],
                "slippage_bps": settings_snapshot["slippage_bps"],
                "risk_fraction": settings_snapshot["risk_fraction"],
                "max_exposure": settings_snapshot["max_exposure"],
                "max_daily_loss": settings_snapshot["max_daily_loss"],
                "max_drawdown": settings_snapshot["max_drawdown"],
                "symbol": symbol,
                "include_equity_curve": True,
            }
            result = run_backtest(frame, **common)
            curve = _curve_from_result(frame, result)
            curves[(market, symbol)] = curve
            # Chronological 70/30 holdout. Parameters are fixed; the test segment
            # is evaluated only after a full-history indicator warm-up.
            split = max(61, min(len(frame) - 1, int(len(frame) * 0.70)))
            oos_result = run_backtest(frame, evaluation_start=split, **common)
            oos_curve = _curve_from_result(frame.iloc[split:], oos_result)
            oos_curves[(market, symbol)] = oos_curve
            oos_closes[(market, symbol)] = frame.close.iloc[split:].astype(float) / float(frame.close.iloc[split])
            trade_count += int(result.get("trades", 0))
            asset_rows.append({
                "market": market, "symbol": symbol, "status": "complete",
                "provider": frame.attrs.get("provider", "unknown"),
                "data_start": frame.index[0].isoformat(),
                "data_end": frame.index[-1].isoformat(),
                "bars": int(len(frame)), "trades": int(result.get("trades", 0)),
                "win_rate_pct": round(float(result.get("win_rate", 0)) * 100, 2),
                "profit_factor": result.get("profit_factor"),
                "expectancy": result.get("expectancy"),
                "fees": result.get("total_fees"),
                "hard_risk_lock": result.get("hard_risk_lock"),
                **_metrics(curve, annualization=365 if market == "crypto" else 252),
                "out_of_sample": {
                    **_metrics(oos_curve, annualization=365 if market == "crypto" else 252),
                    "trades": int(oos_result.get("trades", 0)),
                    "win_rate_pct": round(float(oos_result.get("win_rate", 0)) * 100, 2),
                    "profit_factor": oos_result.get("profit_factor"),
                    "fees": oos_result.get("total_fees"),
                    "evaluation_start": frame.index[split].isoformat(),
                },
            })
        except Exception as exc:
            errors.append({"market": market, "symbol": symbol, "stage": "backtest",
                           "error": str(exc)[:240]})
            asset_rows.append({"market": market, "symbol": symbol, "status": "error",
                               "error": str(exc)[:240]})
        processed_count += 1
        with JOB_LOCK:
            JOB["progress"] = 50 + round(50 * processed_count / max(len(requested), 1))
            JOB["completed"] = round(JOB["total"] * JOB["progress"] / 100)

    if not curves:
        raise RuntimeError("Ningún activo produjo un backtest válido. Revisa proveedor y cobertura.")
    curve_frame = pd.DataFrame(curves).sort_index().ffill()
    asset_returns = curve_frame.pct_change(fill_method=None)
    portfolio_returns = asset_returns.mean(axis=1, skipna=True).fillna(0.0)
    portfolio_equity = float(settings_snapshot["initial_balance"]) * (1 + portfolio_returns).cumprod()
    # Passive benchmark: same assets, equal-weight daily buy-and-hold adjusted closes.
    close_frame = pd.DataFrame({
        key: fetched[key].close.astype(float) / float(fetched[key].close.iloc[0])
        for key in curves
    }).sort_index().ffill()
    benchmark_returns = close_frame.pct_change(fill_method=None).mean(axis=1, skipna=True).fillna(0.0)
    benchmark_equity = float(settings_snapshot["initial_balance"]) * (1 + benchmark_returns).cumprod()

    # Weekly samples keep the API response and dashboard payload bounded.
    sample_index = portfolio_equity.resample("W-FRI").last().dropna().index
    if len(sample_index) == 0:
        sample_index = portfolio_equity.index
    chart = [{
        "date": timestamp.isoformat(),
        "strategy_equity": round(float(portfolio_equity.loc[timestamp]), 2),
        "buy_hold_equity": round(float(benchmark_equity.loc[timestamp]), 2),
    } for timestamp in sample_index]
    oos_frame = pd.DataFrame(oos_curves).sort_index().ffill()
    oos_returns = oos_frame.pct_change(fill_method=None)
    oos_portfolio_returns = oos_returns.mean(axis=1, skipna=True).fillna(0.0)
    oos_portfolio_equity = float(settings_snapshot["initial_balance"]) * (1 + oos_portfolio_returns).cumprod()
    oos_close = pd.DataFrame(oos_closes).sort_index().ffill()
    oos_benchmark_returns = oos_close.pct_change(fill_method=None).mean(axis=1, skipna=True).fillna(0.0)
    oos_benchmark_equity = float(settings_snapshot["initial_balance"]) * (1 + oos_benchmark_returns).cumprod()
    market_summary = []
    for market in universe:
        rows = [row for row in asset_rows if row["market"] == market]
        valid_rows = [row for row in rows if row["status"] == "complete"]
        market_summary.append({
            "market": market, "requested": len(universe[market]),
            "completed": len(valid_rows),
            "failed": sum(row["status"] != "complete" for row in rows),
            "trades": sum(int(row.get("trades", 0)) for row in valid_rows),
            "average_return_pct": round(sum(float(row.get("return_pct", 0)) for row in valid_rows) / len(valid_rows), 3) if valid_rows else None,
            "average_cagr_pct": round(sum(float(row.get("cagr_pct", 0)) for row in valid_rows) / len(valid_rows), 3) if valid_rows else None,
            "average_max_drawdown_pct": round(sum(float(row.get("max_drawdown_pct", 0)) for row in valid_rows) / len(valid_rows), 3) if valid_rows else None,
            "total_fees": round(sum(float(row.get("fees") or 0) for row in valid_rows), 2),
        })
    return {
        "status": "complete", "period": {"start": START_DATE, "end": "2026-12-13"},
        "timeframe": TIMEFRAME, "data_frequency": "daily",
        "execution_model": "Daily OHLC; signal uses prior completed daily bar and executes using next bar logic in QUANTFORGE engine.",
        "portfolio_method": "Equal-weight across available asset daily strategy returns; benchmark is equal-weight adjusted-close buy-and-hold.",
        "costs": {"fee_rate_per_side": settings_snapshot["fee_rate"],
                  "spread_bps": settings_snapshot["spread_bps"],
                  "slippage_bps": settings_snapshot["slippage_bps"]},
        "capital_assumption": {"initial_balance": settings_snapshot["initial_balance"],
                               "allocation": "equal weight, daily rebalanced; independent per-asset strategy curves"},
        "coverage": {"markets_requested": len(universe),
                     "assets_requested": len(requested), "assets_with_data": len(fetched),
                     "assets_backtested": len(curves), "assets_failed": len(errors),
                     "bars_total": sum(len(frame) for frame in fetched.values())},
        "portfolio": _metrics(portfolio_equity, annualization=365),
        "buy_hold_benchmark": _metrics(benchmark_equity, annualization=365),
        "out_of_sample": {
            "method": "Chronological 70/30 holdout per asset; fixed strategy rules; no parameter fitting on the holdout.",
            "portfolio": _metrics(oos_portfolio_equity, annualization=365),
            "buy_hold_benchmark": _metrics(oos_benchmark_equity, annualization=365),
            "trades": sum(int(row.get("out_of_sample", {}).get("trades", 0)) for row in asset_rows if row["status"] == "complete"),
        },
        "trades": trade_count, "markets": market_summary,
        "total_fees": round(sum(float(row.get("fees") or 0) for row in asset_rows if row["status"] == "complete"), 2),
        "assets": sorted(asset_rows, key=lambda row: (row["status"] != "complete",
                                                        -float(row.get("return_pct", -1e9))), reverse=False),
        "errors": errors[:200], "equity_curve": chart,
        "limitations": [
            "El universo es la watchlist configurada en QUANTFORGE, no todos los instrumentos mundiales.",
            "Yahoo Finance no garantiza cobertura, disponibilidad ni calidad uniforme para todos los símbolos.",
            "La prueba usa velas diarias; no reproduce ejecución intradía, colas, impacto de mercado ni financiación.",
            "El universo actual no corrige sesgo de supervivencia de acciones/índices.",
            "Las curvas por activo son independientes; la cartera agregada usa retornos diarios equiponderados.",
            "La cifra de capital es una unidad de cuenta normalizada: no se convierten divisas ni se modela financiación entre monedas."
            "El holdout 70/30 es una validación cronológica simple, no un walk-forward con reajuste ni prueba de ejecución intradía.",
            "Resultados históricos no predicen rentabilidad futura."
        ],
    }


def _worker(universe, settings_snapshot):
    try:
        result = _run(universe, settings_snapshot)
        with JOB_LOCK:
            JOB.update({"status": "complete", "progress": 100, "completed": JOB["total"],
                        "finished_at": datetime.now(timezone.utc).isoformat(),
                        "result": result, "errors": result.get("errors", [])})
    except Exception as exc:
        with JOB_LOCK:
            JOB.update({"status": "error", "finished_at": datetime.now(timezone.utc).isoformat(),
                        "error": str(exc)[:500], "traceback": traceback.format_exc()[-2000:]})
    finally:
        with JOB_LOCK:
            if JOB["status"] == "running":
                JOB["status"] = "error"


def start_research(universe, settings_snapshot):
    with JOB_LOCK:
        if JOB["status"] == "running":
            return {"status": "running", "started_at": JOB["started_at"],
                    "progress": JOB["progress"], "total": JOB["total"]}
        JOB.update({"status": "running", "progress": 0,
                    "total": sum(len(items) for items in universe.values()),
                    "completed": 0, "started_at": datetime.now(timezone.utc).isoformat(),
                    "finished_at": None, "result": None, "errors": []})
    Thread(target=_worker, args=(universe, settings_snapshot), daemon=True,
           name="quantforge-historical-research").start()
    return {"status": "running", "started_at": JOB["started_at"],
            "progress": 0, "total": JOB["total"]}


def research_status():
    with JOB_LOCK:
        return dict(JOB)
