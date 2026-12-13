"""Historical Paper Trading replay built on the same deterministic engine as the live bot.

Signals are generated only from prior completed candles; the next candle open is
used as the historical execution reference. Intrabar stop/target resolution is
pessimistic (stop first if both levels trade). Fees, spread and slippage are
charged on both sides. Results are estimates, not execution guarantees.
"""
from __future__ import annotations

import math
from types import SimpleNamespace

import pandas as pd

from .indicators import validate_ohlcv, atr
from .engine import (
    generate_ranked_candidates,
    rebase_signal,
    calculate_position_size,
    resolve_exit,
)
from .position_intelligence import assess_position
from .quant_research import volatility_forecast, risk_throttle, black_swan_risk
from .specialists import market_regime, anomaly_detection


def _finite_parameter(name, value, low, high, *, inclusive_low=True):
    if isinstance(value, bool):
        raise ValueError(f"{name} must be a finite number.")
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        raise ValueError(f"{name} must be a finite number.")
    if not math.isfinite(number) or number > high or (number < low if inclusive_low else number <= low):
        raise ValueError(f"{name} must be between {low} and {high}.")
    return number


def _ratio(numerator, denominator):
    return round(float(numerator / denominator), 4) if denominator > 1e-12 else None


def _mark_equity(cash, position, mark, fee_rate, cost):
    if position is None:
        return cash
    exit_price = mark * (1 - cost if position["side"] == "long" else 1 + cost)
    direction = 1 if position["side"] == "long" else -1
    gross = (exit_price - position["entry"]) * position["quantity"] * direction
    exit_fee = abs(exit_price * position["quantity"]) * fee_rate
    return cash + position["margin"] + gross - exit_fee


def run_backtest(
    frame,
    initial_balance=10000,
    fee_rate=.001,
    spread_bps=2,
    slippage_bps=3,
    risk_fraction=.005,
    max_exposure=.25,
    max_daily_loss=.03,
    max_drawdown=.10,
    fast_period=20,
    slow_period=50,
    rsi_long_min=45,
    rsi_long_max=72,
    rsi_short_min=28,
    rsi_short_max=55,
    stop_atr=2.0,
    reward_r=3.0,
    evaluation_start=0,
    *,
    long_only=False,
    allowed_strategies=None,
    regime="auto",
    volatility_regime="auto",
    regime_confidence=0.0,
    trailing_atr_frame=None,
    symbol="BACKTEST",
    include_equity_curve=False,
):
    """Replay the live strategy ensemble and shared sizing/exit rules.

    The legacy EMA/RSI tuning arguments remain accepted for API compatibility;
    actual candidate rules and stop/target geometry now come from the shared
    strategy ensemble. Use allowed_strategies and long_only for research filters.
    Supply trailing_atr_frame when replaying a non-hourly strategy timeframe and
    an independently timestamped hourly ATR series is available.
    """
    data = validate_ohlcv(frame)
    initial_balance = _finite_parameter("initial_balance", initial_balance, 0, 1e15, inclusive_low=False)
    fee_rate = _finite_parameter("fee_rate", fee_rate, 0, .05)
    spread_bps = _finite_parameter("spread_bps", spread_bps, 0, 1000)
    slippage_bps = _finite_parameter("slippage_bps", slippage_bps, 0, 1000)
    risk_fraction = _finite_parameter("risk_fraction", risk_fraction, 0, .1, inclusive_low=False)
    max_exposure = _finite_parameter("max_exposure", max_exposure, 0, 1, inclusive_low=False)
    max_daily_loss = _finite_parameter("max_daily_loss", max_daily_loss, 0, .5, inclusive_low=False)
    max_drawdown = _finite_parameter("max_drawdown", max_drawdown, 0, .9, inclusive_low=False)
    if isinstance(evaluation_start, bool) or not isinstance(evaluation_start, int) or evaluation_start < 0:
        raise ValueError("evaluation_start must be a non-negative integer.")
    # Retain validation for old callers, although signal-specific exits now
    # define their own stop/target distances.
    _finite_parameter("stop_atr", stop_atr, .1, 10, inclusive_low=False)
    _finite_parameter("reward_r", reward_r, .1, 20, inclusive_low=False)
    if isinstance(fast_period, bool) or not isinstance(fast_period, int) or not 2 <= fast_period <= 200:
        raise ValueError("fast_period must be an integer from 2 to 200.")
    if isinstance(slow_period, bool) or not isinstance(slow_period, int) or not fast_period < slow_period <= 500:
        raise ValueError("slow_period must be an integer greater than fast_period and at most 500.")
    for name, value in (("rsi_long_min", rsi_long_min), ("rsi_long_max", rsi_long_max),
                        ("rsi_short_min", rsi_short_min), ("rsi_short_max", rsi_short_max)):
        _finite_parameter(name, value, 0, 100)
    if rsi_long_min >= rsi_long_max or rsi_short_min >= rsi_short_max:
        raise ValueError("RSI bounds must be increasing.")

    if trailing_atr_frame is not None:
        trailing_data = validate_ohlcv(trailing_atr_frame)
        trailing_atr = atr(trailing_data).reindex(data.index, method="ffill")
    else:
        trailing_atr = atr(data)

    allowed = {str(item).upper() for item in allowed_strategies} if allowed_strategies else None
    allowed_sides = {"long"} if long_only else {"long", "short"}
    cash = float(initial_balance)
    position = None
    equity_curve = []
    trades = []
    total_fees = 0.0
    active_bars = 0
    cost = (spread_bps + slippage_bps) / 10000.0
    start_index = min(evaluation_start, len(data) - 1)
    peak_equity = float(initial_balance)
    day_start_equity = float(initial_balance)
    risk_day = data.index[start_index].date()
    hard_lock_reason = None

    for i in range(start_index, len(data)):
        row = data.iloc[i]
        open_price, high, low, close = map(float, (row.open, row.high, row.low, row.close))
        # Replay the broker's daily-loss and latched maximum-drawdown locks
        # using the previous completed bar's marked equity.
        current_day = data.index[i].date()
        previous_mark = float(data.close.iloc[i - 1]) if i > 0 else close
        equity_before_bar = _mark_equity(cash, position, previous_mark, fee_rate, cost)
        if current_day != risk_day:
            risk_day = current_day
            day_start_equity = equity_before_bar
            if hard_lock_reason == "Daily loss limit reached.":
                hard_lock_reason = None
        peak_equity = max(peak_equity, equity_before_bar)
        daily_loss = (day_start_equity - equity_before_bar) / max(day_start_equity, 1.0)
        drawdown_now = (peak_equity - equity_before_bar) / max(peak_equity, 1.0)
        if daily_loss >= max_daily_loss:
            hard_lock_reason = "Daily loss limit reached."
        elif drawdown_now >= max_drawdown:
            hard_lock_reason = "Maximum drawdown reached."
        if not all(math.isfinite(x) and x > 0 for x in (open_price, high, low, close)):
            equity_curve.append(_mark_equity(cash, position, close if math.isfinite(close) and close > 0 else 1.0, fee_rate, cost))
            continue

        if position is not None:
            active_bars += 1
            bar_exit = resolve_exit(
                SimpleNamespace(side=position["side"], stop=position["stop"], target=position["target"]),
                open_price, high, low,
            )
            if bar_exit.get("status") == "invalid_data":
                equity_curve.append(cash if position is None else
                                _mark_equity(cash, position, close, fee_rate, cost))
                continue

            if bar_exit.get("status") == "exit":
                raw_exit = float(bar_exit["price"])
                exit_price = raw_exit * (1 - cost if position["side"] == "long" else 1 + cost)
                direction = 1 if position["side"] == "long" else -1
                gross = (exit_price - position["entry"]) * position["quantity"] * direction
                exit_fee = abs(exit_price * position["quantity"]) * fee_rate
                net = gross - position["entry_fee"] - exit_fee
                cash += position["margin"] + gross - exit_fee
                total_fees += exit_fee
                trades.append({
                    "symbol": position["symbol"], "strategy": position["strategy"],
                    "side": position["side"], "entry": position["entry"],
                    "exit": exit_price, "quantity": position["quantity"],
                    "pnl": net, "gross_pnl": gross,
                    "fees": position["entry_fee"] + exit_fee,
                    "exit_reason": bar_exit["reason"],
                    "bars_held": i - position["entry_index"],
                    "signal_time": position["signal_time"],
                    "entry_time": str(data.index[i]),
                    "exit_time": str(data.index[i]),
                    "closed_at": str(data.index[i]),
                    "risk_multiplier": position["risk_multiplier"],
                })
                position = None
            else:
                favourable = high if position["side"] == "long" else low
                if position["side"] == "long":
                    position["best_price"] = max(position["best_price"], favourable)
                else:
                    position["best_price"] = min(position["best_price"], favourable)

                # Match the live supervisor's information boundary: only use
                # ATR from a completed prior bar when managing this bar.
                known_atr = float(trailing_atr.iloc[i - 1]) if i > 0 and pd.notna(trailing_atr.iloc[i - 1]) else None
                management_position = SimpleNamespace(
                    symbol=position["symbol"], side=position["side"],
                    entry=position["entry"], stop=position["stop"],
                    target=position["target"], initial_stop=position["initial_stop"],
                    initial_stop_estimated=False, best_price=position["best_price"],
                    opened_at=str(data.index[position["entry_index"]]),
                )
                management = assess_position(management_position, close, known_atr)
                candidate = management.get("proposed_stop")
                if candidate is not None:
                    if position["side"] == "long" and position["stop"] < candidate < close:
                        position["stop"] = float(candidate)
                    elif position["side"] == "short" and close < candidate < position["stop"]:
                        position["stop"] = float(candidate)

            equity_curve.append(_mark_equity(cash, position, close, fee_rate, cost))
            continue

        # The final row in this slice is deliberately treated as the forming
        # candle by the strategy functions; all signals therefore use bars
        # through i-1, just as the live scan does.
        if i < 61 or hard_lock_reason:
            equity_curve.append(_mark_equity(cash, position, close, fee_rate, cost))
            continue
        risk_analysis_failed = False
        try:
            completed_window = data.iloc[:i + 1]
            risk_window = completed_window.iloc[:-1]
            forecast = volatility_forecast(risk_window)
            current_volatility_regime = (
                volatility_regime if volatility_regime != "auto"
                else forecast.get("volatility_regime", "stable")
            )
            volatility_context = {
                **forecast,
                "volatility_regime": current_volatility_regime,
            }
            regime_report = market_regime(risk_window) if regime == "auto" else {
                "regime": regime, "confidence": regime_confidence,
            }
            current_regime = regime_report.get("regime", "unknown")
            current_regime_confidence = float(regime_report.get("confidence", 0.0) or 0.0)
            anomaly_context = anomaly_detection(risk_window)
            black_swan_context = black_swan_risk(anomaly_context, {"risk_headlines": []})
            _, ranked, _ = generate_ranked_candidates(
                completed_window, symbol,
                regime=current_regime, volatility_regime=current_volatility_regime,
                regime_confidence=current_regime_confidence,
            )
        except (ValueError, KeyError, TypeError):
            # Missing/invalid risk context must never be treated as a stable
            # regime. Fail closed for new entries while preserving open trades.
            risk_analysis_failed = True
            volatility_context = {"status": "error", "volatility_regime": "unknown"}
            current_volatility_regime = "unknown"
            current_regime = "unknown"
            current_regime_confidence = 0.0
            anomaly_context = {"status": "error", "anomaly": True}
            black_swan_context = {"level": "elevated"}
            ranked = []

        throttle = risk_throttle(
            volatility_context,
            anomaly={"anomaly": risk_analysis_failed or bool(anomaly_context.get("anomaly"))},
            black_swan=black_swan_context,
            trade_history=trades,
            now=data.index[i].to_pydatetime() if hasattr(data.index[i], "to_pydatetime") else data.index[i],
        )
        risk_multiplier = min(1.0, max(0.0, float(throttle.get("risk_multiplier", 0.0))))
        if risk_multiplier <= 0:
            equity_curve.append(cash)
            continue

        selected = next((
            signal for signal in ranked
            if str(signal.side).lower() in allowed_sides
            and (allowed is None or str(signal.strategy).upper() in allowed)
        ), None)
        if selected is None:
            equity_curve.append(cash)
            continue

        signal_atr = float(atr(data.iloc[:i]).iloc[-1]) if i > 0 else float("nan")
        if not math.isfinite(signal_atr) or signal_atr <= 0:
            equity_curve.append(cash)
            continue
        adjusted, rejection = rebase_signal(selected, open_price, signal_atr, max_distance_atr=0.5)
        if adjusted is None:
            equity_curve.append(cash)
            continue

        entry = open_price * (1 + cost if adjusted.side == "long" else 1 - cost)
        stop, target = float(adjusted.stop), float(adjusted.target)
        if adjusted.side == "long" and not stop < entry < target:
            equity_curve.append(cash)
            continue
        if adjusted.side == "short" and not target < entry < stop:
            equity_curve.append(cash)
            continue

        equity = cash
        decision = calculate_position_size(
            equity, entry, stop, risk_fraction * risk_multiplier,
            max_exposure=0.25, current_exposure=0.0,
        )
        if not decision.allowed:
            equity_curve.append(cash)
            continue
        quantity = float(decision.quantity)
        margin = quantity * entry
        entry_fee = margin * fee_rate
        if not all(math.isfinite(x) for x in (quantity, margin, entry_fee)) or quantity <= 0 or margin + entry_fee > cash:
            equity_curve.append(cash)
            continue

        cash -= margin + entry_fee
        total_fees += entry_fee
        signal_time = str(data.index[i - 1])
        position = {
            "symbol": str(adjusted.symbol), "strategy": str(adjusted.strategy),
            "side": str(adjusted.side), "entry": entry, "stop": stop,
            "target": target, "initial_stop": stop, "best_price": entry,
            "quantity": quantity, "margin": margin, "entry_fee": entry_fee,
            "entry_index": i, "signal_time": signal_time,
            "risk_multiplier": risk_multiplier,
        }
        # The next-bar open is the simulated fill. Conservatively inspect the
        # remainder of that same OHLC bar for a stop/target touch rather than
        # granting the new position an unearned one-bar grace period.
        active_bars += 1
        entry_bar_exit = resolve_exit(
            SimpleNamespace(side=position["side"], stop=position["stop"], target=position["target"]),
            open_price, high, low,
        )
        if entry_bar_exit.get("status") == "exit":
            raw_exit = float(entry_bar_exit["price"])
            exit_price = raw_exit * (1 - cost if position["side"] == "long" else 1 + cost)
            direction = 1 if position["side"] == "long" else -1
            gross = (exit_price - position["entry"]) * position["quantity"] * direction
            exit_fee = abs(exit_price * position["quantity"]) * fee_rate
            net = gross - position["entry_fee"] - exit_fee
            cash += position["margin"] + gross - exit_fee
            total_fees += exit_fee
            trades.append({
                "symbol": position["symbol"], "strategy": position["strategy"],
                "side": position["side"], "entry": position["entry"],
                "exit": exit_price, "quantity": position["quantity"],
                "pnl": net, "gross_pnl": gross,
                "fees": position["entry_fee"] + exit_fee,
                "exit_reason": entry_bar_exit["reason"], "bars_held": 0,
                "signal_time": position["signal_time"],
                "entry_time": str(data.index[i]), "exit_time": str(data.index[i]),
                "closed_at": str(data.index[i]),
                "risk_multiplier": position["risk_multiplier"],
            })
            position = None
            equity_curve.append(cash)
        else:
            equity_curve.append(_mark_equity(cash, position, close, fee_rate, cost))

    final_mark = float(data.close.iloc[-1])
    final_equity = _mark_equity(cash, position, final_mark, fee_rate, cost)
    curve = pd.Series(equity_curve, dtype=float)
    returns = curve.pct_change().replace([float("inf"), -float("inf")], float("nan")).dropna()
    peak = curve.cummax() if len(curve) else pd.Series(dtype=float)
    drawdowns = (peak - curve) / peak.replace(0, float("nan")) if len(curve) else pd.Series(dtype=float)
    max_drawdown = float(drawdowns.max()) if len(drawdowns) else 0.0
    pnls = [float(trade["pnl"]) for trade in trades]
    winners = [value for value in pnls if value > 0]
    losers = [value for value in pnls if value < 0]
    gross_wins, gross_losses = sum(winners), abs(sum(losers))
    downside = returns[returns < 0]
    sharpe = _ratio(returns.mean(), returns.std(ddof=1)) if len(returns) > 1 else None
    sortino = _ratio(returns.mean(), downside.std(ddof=1)) if len(downside) > 1 else None
    first_close = float(data.close.iloc[start_index])
    buy_hold = (final_mark / first_close - 1) * 100 if first_close > 0 else 0.0

    return {
        **({"_equity_curve": [round(float(value), 8) for value in equity_curve]}
           if include_equity_curve else {}),
        "initial_balance": round(initial_balance, 2),
        "final_equity": round(final_equity, 2),
        "return_pct": round((final_equity / initial_balance - 1) * 100, 2),
        "buy_hold_return_pct": round(buy_hold, 2),
        "trades": len(trades),
        "win_rate": round(len(winners) / len(trades), 4) if trades else 0,
        "profit_factor": round(gross_wins / gross_losses, 4) if gross_losses else None,
        "expectancy": round(sum(pnls) / len(pnls), 4) if pnls else 0,
        "average_win": round(sum(winners) / len(winners), 4) if winners else None,
        "average_loss": round(sum(losers) / len(losers), 4) if losers else None,
        "max_drawdown": round(max_drawdown, 4),
        "sharpe_per_bar": sharpe,
        "sortino_per_bar": sortino,
        "bars_evaluated": len(equity_curve),
        "exposure_pct": round(active_bars / max(len(equity_curve), 1), 4),
        "total_fees": round(total_fees, 4),
        "open_position_at_end": position is not None,
        "hard_risk_lock": hard_lock_reason,
        "equity_curve": [round(float(value), 2) for value in equity_curve],
        "trade_log": trades,
        "parameters": {
            "engine": "shared_live_strategy_ensemble",
            "long_only": bool(long_only),
            "allowed_strategies": sorted(allowed) if allowed is not None else "all",
            "regime": regime,
            "volatility_regime": volatility_regime,
            "risk_throttle": "shared risk_throttle with historical clock and closed-trade streak",
            "regime_confidence": regime_confidence,
            "risk_fraction": risk_fraction,
            "max_daily_loss": max_daily_loss,
            "max_drawdown": max_drawdown,
            "legacy_ema_parameters_retained_for_api_compatibility": {
                "fast_period": fast_period, "slow_period": slow_period,
                "rsi_long_min": rsi_long_min, "rsi_long_max": rsi_long_max,
                "rsi_short_min": rsi_short_min, "rsi_short_max": rsi_short_max,
                "stop_atr": stop_atr, "reward_r": reward_r,
            },
        },
        "cost_assumptions": {
            "fee_rate_per_side": fee_rate, "spread_bps_per_side": spread_bps,
            "slippage_bps_per_side": slippage_bps,
            "estimated_round_trip_cost_bps": round(2 * (fee_rate * 10000 + spread_bps + slippage_bps), 3),
        },
        "execution_model": "Shared strategy ensemble; prior-completed-bar signals; next-bar open repricing with 0.5 ATR drift guard; shared position sizing; completed OHLC stop-first exits; shared break-even/trailing-stop management using prior completed ATR.",
        "note": "Historical OHLCV estimate using shared Paper Trading signal, sizing and protection primitives. OHLC intrabar order is unknown; stop-first handling is conservative. Not a forecast or execution guarantee.",
    }


def run_intrabar_backtest(
    signal_frame,
    minute_frame,
    signal_timeframe,
    initial_balance=10000,
    fee_rate=.001,
    spread_bps=2,
    slippage_bps=3,
    risk_fraction=.005,
    max_exposure=.25,
    max_daily_loss=.03,
    max_drawdown=.10,
    *,
    long_only=False,
    allowed_strategies=None,
    symbol="BTC/USDT",
    market="crypto",
    evaluation_start=61,
    trailing_enabled=True,
):
    """Replay higher-timeframe signals with the live 1m exit supervisor.

    The higher-timeframe engine only decides at completed signal-bar boundaries.
    Every open position is then supervised against each completed 1m OHLC bar;
    trailing management uses only hourly ATR values that were knowable at that
    minute. The minute frame must cover the entire evaluated signal interval.
    """
    from .indicators import validate_ohlcv

    durations = {"1h": pd.Timedelta(hours=1),
                 "4h": pd.Timedelta(hours=4),
                 "1d": pd.Timedelta(days=1)}
    if signal_timeframe not in durations:
        raise ValueError("signal_timeframe must be 1h, 4h, or 1d.")
    data = validate_ohlcv(signal_frame)
    minutes = validate_ohlcv(minute_frame)
    if not isinstance(minutes.index, pd.DatetimeIndex) or minutes.index.tz is None:
        raise ValueError("Minute execution history must use a timezone-aware DatetimeIndex.")
    if not minutes.index.is_monotonic_increasing or minutes.index.has_duplicates:
        raise ValueError("Minute execution history must be strictly chronological and unique.")
    if len(data) < 63:
        raise ValueError("At least 63 signal-timeframe candles are required.")
    if market == "crypto":
        expected_signal = pd.date_range(data.index[0], data.index[-1],
                                        freq=durations[signal_timeframe])
        missing_signal = expected_signal.difference(data.index)
        if len(missing_signal):
            raise ValueError(
                f"Crypto signal history contains {len(missing_signal)} missing {signal_timeframe} candles."
            )
    if isinstance(evaluation_start, bool) or not isinstance(evaluation_start, int) or not 61 <= evaluation_start < len(data):
        raise ValueError("evaluation_start must be an integer within the signal history, at or after bar 61.")
    first_eval = data.index[evaluation_start]
    required_start = pd.Timestamp(first_eval)
    final_interval_start = pd.Timestamp(data.index[-1])
    final_interval_end = final_interval_start + durations[signal_timeframe]
    actual_end = pd.Timestamp(minutes.index[-1]) + pd.Timedelta(minutes=1)
    if actual_end <= final_interval_start or actual_end > final_interval_end:
        raise ValueError("One-minute history does not end inside the final signal interval.")
    required_end = actual_end
    if minutes.index[0] > required_start or minutes.index[-1] < required_end - pd.Timedelta(minutes=1):
        raise ValueError("One-minute history does not cover the full evaluated signal period.")
    if market == "crypto":
        expected = pd.date_range(minutes.index[0], minutes.index[-1], freq="min")
        if len(expected.difference(minutes.index)):
            raise ValueError("One-minute crypto history contains gaps; replay is incomplete.")

    initial_balance = _finite_parameter("initial_balance", initial_balance, 0, 1e15, inclusive_low=False)
    fee_rate = _finite_parameter("fee_rate", fee_rate, 0, .05)
    spread_bps = _finite_parameter("spread_bps", spread_bps, 0, 1000)
    slippage_bps = _finite_parameter("slippage_bps", slippage_bps, 0, 1000)
    risk_fraction = _finite_parameter("risk_fraction", risk_fraction, 0, .1, inclusive_low=False)
    max_exposure = _finite_parameter("max_exposure", max_exposure, 0, 1, inclusive_low=False)
    max_daily_loss = _finite_parameter("max_daily_loss", max_daily_loss, 0, .5, inclusive_low=False)
    max_drawdown = _finite_parameter("max_drawdown", max_drawdown, 0, .9, inclusive_low=False)

    # Hourly candles are reconstructed from the same 1m execution tape. A
    # right-labelled hourly bar becomes available only at its close timestamp.
    minute_times = minutes.index
    minute_open = minutes["open"].to_numpy(dtype=float)
    minute_high = minutes["high"].to_numpy(dtype=float)
    minute_low = minutes["low"].to_numpy(dtype=float)
    minute_close = minutes["close"].to_numpy(dtype=float)
    hourly = minutes.resample("1h", label="right", closed="left").agg({
        "open": "first", "high": "max", "low": "min",
        "close": "last", "volume": "sum",
    }).dropna(subset=["open", "high", "low", "close"])
    hourly_atr = atr(hourly)
    hourly_values = hourly_atr.dropna()
    hourly_times = hourly_values.index

    allowed = {str(item).upper() for item in allowed_strategies} if allowed_strategies else None
    allowed_sides = {"long"} if long_only else {"long", "short"}
    cash = float(initial_balance)
    position = None
    trades = []
    equity_curve = []
    total_fees = 0.0
    peak_equity = initial_balance
    day_start_equity = initial_balance
    risk_day = required_start.date()
    hard_lock_reason = None
    cost = (spread_bps + slippage_bps) / 10000.0
    minute_cursor = int(minute_times.searchsorted(required_start, side="left"))

    def close_position(raw_price, reason, timestamp, bar_index):
        nonlocal cash, position, total_fees
        direction = 1 if position["side"] == "long" else -1
        exit_price = raw_price * (1 - cost if direction == 1 else 1 + cost)
        gross = (exit_price - position["entry"]) * position["quantity"] * direction
        exit_fee = abs(exit_price * position["quantity"]) * fee_rate
        net = gross - position["entry_fee"] - exit_fee
        cash += position["margin"] + gross - exit_fee
        total_fees += exit_fee
        trades.append({
            "symbol": position["symbol"], "strategy": position["strategy"],
            "side": position["side"], "entry": position["entry"], "exit": exit_price,
            "quantity": position["quantity"], "pnl": net, "gross_pnl": gross,
            "fees": position["entry_fee"] + exit_fee, "exit_reason": reason,
            "bars_held": bar_index - position["entry_bar"],
            "signal_time": position["signal_time"], "entry_time": position["entry_time"],
            "exit_time": str(timestamp), "closed_at": str(timestamp),
            "risk_multiplier": position["risk_multiplier"],
        })
        position = None
        return net

    for i in range(evaluation_start, len(data)):
        interval_start = pd.Timestamp(data.index[i])
        interval_end = (pd.Timestamp(data.index[i + 1])
                        if i + 1 < len(data) else required_end)
        minute_end = int(minute_times.searchsorted(interval_end, side="left"))
        if minute_cursor >= minute_end:
            continue

        # No pyramiding/re-entry inside a signal candle. If flat at its start,
        # make exactly one decision using only completed higher-timeframe bars.
        if position is None and hard_lock_reason is None:
            failed = False
            try:
                # At the start of interval i, only bars strictly before i are complete.
                window = data.iloc[:i]
                forecast = volatility_forecast(window)
                vol_context = {**forecast,
                    "volatility_regime": forecast.get("volatility_regime", "stable")}
                regime_report = market_regime(window)
                anomaly_context = anomaly_detection(window)
                black_swan = black_swan_risk(anomaly_context, {"risk_headlines": []})
                _, ranked, _ = generate_ranked_candidates(
                    window, symbol, regime=regime_report.get("regime", "unknown"),
                    volatility_regime=vol_context["volatility_regime"],
                    regime_confidence=float(regime_report.get("confidence", 0) or 0),
                )
            except (ValueError, KeyError, TypeError, ZeroDivisionError):
                failed = True
                vol_context = {"status": "error", "volatility_regime": "unknown"}
                anomaly_context = {"anomaly": True}
                black_swan = {"level": "elevated"}
                ranked = []
            throttle = risk_throttle(
                vol_context,
                anomaly={"anomaly": failed or bool(anomaly_context.get("anomaly"))},
                black_swan=black_swan,
                trade_history=trades,
                now=interval_start.to_pydatetime(),
            )
            risk_multiplier = min(1.0, max(0.0, float(throttle.get("risk_multiplier", 0))))
            selected = next((signal for signal in ranked
                if str(signal.side).lower() in allowed_sides
                and (allowed is None or str(signal.strategy).upper() in allowed)), None)
            signal_atr = float(atr(data.iloc[:i]).iloc[-1])
            if selected is not None and risk_multiplier > 0 and math.isfinite(signal_atr) and signal_atr > 0:
                entry_bar_index = int(minute_times.searchsorted(interval_start, side="left"))
                if entry_bar_index < minute_end:
                    reference = float(minute_open[entry_bar_index])
                    adjusted, _ = rebase_signal(selected, reference, signal_atr, max_distance_atr=0.5)
                    if adjusted is not None:
                        entry = reference * (1 + cost if adjusted.side == "long" else 1 - cost)
                        stop, target = float(adjusted.stop), float(adjusted.target)
                        valid_geometry = (stop < entry < target if adjusted.side == "long"
                                          else target < entry < stop)
                        if valid_geometry:
                            decision = calculate_position_size(
                                cash, entry, stop, risk_fraction * risk_multiplier,
                                max_exposure=max_exposure, current_exposure=0,
                            )
                            quantity = float(decision.quantity)
                            margin = quantity * entry
                            entry_fee = margin * fee_rate
                            if decision.allowed and quantity > 0 and margin + entry_fee <= cash:
                                cash -= margin + entry_fee
                                total_fees += entry_fee
                                position = {
                                    "symbol": str(adjusted.symbol), "strategy": str(adjusted.strategy),
                                    "side": str(adjusted.side), "entry": entry, "stop": stop,
                                    "target": target, "initial_stop": stop, "best_price": entry,
                                    "quantity": quantity, "margin": margin, "entry_fee": entry_fee,
                                    "entry_bar": entry_bar_index, "signal_time": str(data.index[i - 1]),
                                    "entry_time": str(minutes.index[entry_bar_index]),
                                    "risk_multiplier": risk_multiplier,
                                }

        while minute_cursor < minute_end:
            timestamp = minute_times[minute_cursor]
            op = float(minute_open[minute_cursor])
            high = float(minute_high[minute_cursor])
            low = float(minute_low[minute_cursor])
            close = float(minute_close[minute_cursor])
            if not all(math.isfinite(x) and x > 0 for x in (op, high, low, close)):
                raise ValueError(f"Invalid 1m OHLCV bar at {timestamp}.")
            current_equity = (cash if position is None else
                              _mark_equity(cash, position, close, fee_rate, cost))
            current_day = timestamp.date()
            if current_day != risk_day:
                risk_day = current_day
                day_start_equity = current_equity
                if hard_lock_reason == "Daily loss limit reached.":
                    hard_lock_reason = None
            peak_equity = max(peak_equity, current_equity)
            if (day_start_equity - current_equity) / max(day_start_equity, 1) >= max_daily_loss:
                hard_lock_reason = "Daily loss limit reached."
            elif (peak_equity - current_equity) / max(peak_equity, 1) >= max_drawdown:
                hard_lock_reason = "Maximum drawdown reached."

            if position is not None:
                result = resolve_exit(
                    SimpleNamespace(side=position["side"], stop=position["stop"], target=position["target"]),
                    op, high, low,
                )
                if result.get("status") == "invalid_data":
                    raise ValueError(f"Invalid 1m exit data at {timestamp}.")
                if result.get("status") == "exit":
                    close_position(float(result["price"]), result["reason"], timestamp, minute_cursor)
                    # Re-evaluate hard risk locks against realized cash immediately.
                    # The candle may recover before its close after an intrabar stop;
                    # using only its close mark can otherwise permit a fresh entry
                    # at the next signal boundary after the realized loss breached
                    # the daily-loss or latched drawdown limit.
                    realized_equity = cash
                    peak_equity = max(peak_equity, realized_equity)
                    realized_daily_loss = (day_start_equity - realized_equity) / max(day_start_equity, 1)
                    realized_drawdown = (peak_equity - realized_equity) / max(peak_equity, 1)
                    if realized_daily_loss >= max_daily_loss:
                        hard_lock_reason = "Daily loss limit reached."
                    elif realized_drawdown >= max_drawdown:
                        hard_lock_reason = "Maximum drawdown reached."
                else:
                    favourable = high if position["side"] == "long" else low
                    if position["side"] == "long":
                        position["best_price"] = max(position["best_price"], favourable)
                    else:
                        position["best_price"] = min(position["best_price"], favourable)
                    known_idx = int(hourly_times.searchsorted(timestamp, side="right")) - 1
                    known_atr = float(hourly_values.iloc[known_idx]) if known_idx >= 0 else None
                    managed = SimpleNamespace(
                        symbol=position["symbol"], side=position["side"], entry=position["entry"],
                        stop=position["stop"], target=position["target"],
                        initial_stop=position["initial_stop"], initial_stop_estimated=False,
                        best_price=position["best_price"], opened_at=position["entry_time"],
                    )
                    proposed = (assess_position(managed, close, known_atr).get("proposed_stop")
                                if trailing_enabled else None)
                    if proposed is not None:
                        if position["side"] == "long" and position["stop"] < proposed < close:
                            position["stop"] = float(proposed)
                        elif position["side"] == "short" and close < proposed < position["stop"]:
                            position["stop"] = float(proposed)
            equity_curve.append(_mark_equity(cash, position, close, fee_rate, cost))
            minute_cursor += 1

    final_mark = float(minute_close[-1])
    final_equity = _mark_equity(cash, position, final_mark, fee_rate, cost)
    curve = pd.Series(equity_curve, dtype=float)
    returns = curve.pct_change().replace([float("inf"), -float("inf")], float("nan")).dropna()
    peak = curve.cummax() if len(curve) else pd.Series(dtype=float)
    drawdowns = (peak - curve) / peak.replace(0, float("nan")) if len(curve) else pd.Series(dtype=float)
    pnls = [float(t["pnl"]) for t in trades]
    winners = [p for p in pnls if p > 0]
    losers = [p for p in pnls if p < 0]
    gross_wins, gross_losses = sum(winners), abs(sum(losers))
    downside = returns[returns < 0]
    return {
        "initial_balance": round(initial_balance, 2),
        "final_equity": round(final_equity, 2),
        "return_pct": round((final_equity / initial_balance - 1) * 100, 4),
        "trades": len(trades),
        "win_rate": round(len(winners) / len(trades), 4) if trades else 0,
        "profit_factor": _ratio(gross_wins, gross_losses),
        "expectancy": round(sum(pnls) / len(pnls), 4) if pnls else 0,
        "max_drawdown": round(float(drawdowns.max()), 6) if len(drawdowns) else 0,
        "sharpe": _ratio(returns.mean(), returns.std(ddof=1)) if len(returns) > 1 else None,
        "sortino": _ratio(returns.mean(), downside.std(ddof=1)) if len(downside) > 1 else None,
        "total_fees": round(total_fees, 4),
        "trade_log": trades,
        "open_position_at_end": position is not None,
        "hard_risk_lock": hard_lock_reason,
        "signal_timeframe": signal_timeframe,
        "evaluation_start": evaluation_start,
        "trailing_enabled": bool(trailing_enabled),
        "exit_timeframe": "1m",
        "trailing_atr_timeframe": "1h",
        "execution_bars": len(equity_curve),
        "data_start": str(minute_times[0]),
        "data_end": str(minute_times[-1]),
        "warning": "Research replay only; historical OHLCV cannot reproduce queue position, market impact or guaranteed fills.",
    }