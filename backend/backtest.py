"""Deterministic OHLCV backtest with conservative intrabar stop/target handling.

Signals are formed from completed prior candles and entered on the next candle close.
If a candle touches both stop and target, the stop is assumed to fill first.
All outputs are historical estimates, not execution guarantees.
"""
import math
import pandas as pd

from .indicators import validate_ohlcv, ema, rsi, atr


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


def run_backtest(frame, initial_balance=10000, fee_rate=.001, spread_bps=2,
                 slippage_bps=3, risk_fraction=.005, fast_period=20,
                 slow_period=50, rsi_long_min=45, rsi_long_max=72,
                 rsi_short_min=28, rsi_short_max=55, stop_atr=2.0,
                 reward_r=3.0, evaluation_start=0):
    data = validate_ohlcv(frame)
    initial_balance = _finite_parameter("initial_balance", initial_balance, 0, 1e15, inclusive_low=False)
    fee_rate = _finite_parameter("fee_rate", fee_rate, 0, .05)
    spread_bps = _finite_parameter("spread_bps", spread_bps, 0, 1000)
    slippage_bps = _finite_parameter("slippage_bps", slippage_bps, 0, 1000)
    risk_fraction = _finite_parameter("risk_fraction", risk_fraction, 0, .1, inclusive_low=False)
    stop_atr = _finite_parameter("stop_atr", stop_atr, .1, 10, inclusive_low=False)
    reward_r = _finite_parameter("reward_r", reward_r, .1, 20, inclusive_low=False)
    if isinstance(fast_period, bool) or not isinstance(fast_period, int) or not 2 <= fast_period <= 200:
        raise ValueError("fast_period must be an integer from 2 to 200.")
    if isinstance(slow_period, bool) or not isinstance(slow_period, int) or not fast_period < slow_period <= 500:
        raise ValueError("slow_period must be an integer greater than fast_period and at most 500.")
    for name, value in (("rsi_long_min", rsi_long_min), ("rsi_long_max", rsi_long_max),
                        ("rsi_short_min", rsi_short_min), ("rsi_short_max", rsi_short_max)):
        _finite_parameter(name, value, 0, 100)
    if rsi_long_min >= rsi_long_max or rsi_short_min >= rsi_short_max:
        raise ValueError("RSI bounds must be increasing.")

    close = data.close
    fast, slow = ema(close, fast_period), ema(close, slow_period)
    momentum, volatility = rsi(close), atr(data)
    cash = float(initial_balance)
    quantity = 0.0
    side = None
    entry = stop = target = 0.0
    entry_fee = 0.0
    entry_index = None
    equity_curve = []
    trades = []
    active_bars = 0
    total_fees = 0.0
    cost = (spread_bps + slippage_bps) / 10000.0
    start_index = max(2, min(int(evaluation_start), len(data) - 1))

    for i in range(start_index, len(data)):
        row = data.iloc[i]
        px = float(row.close)
        if quantity == 0:
            previous = i - 1
            if (pd.notna(fast.iloc[previous]) and pd.notna(slow.iloc[previous])
                    and pd.notna(volatility.iloc[previous])):
                cross_up = fast.iloc[previous] > slow.iloc[previous] and fast.iloc[previous-1] <= slow.iloc[previous-1]
                cross_down = fast.iloc[previous] < slow.iloc[previous] and fast.iloc[previous-1] >= slow.iloc[previous-1]
                direction = "long" if cross_up and rsi_long_min <= momentum.iloc[previous] <= rsi_long_max else (
                    "short" if cross_down and rsi_short_min <= momentum.iloc[previous] <= rsi_short_max else None)
                if direction:
                    entry = px * (1 + cost if direction == "long" else 1 - cost)
                    distance = stop_atr * float(volatility.iloc[previous])
                    stop = entry - distance if direction == "long" else entry + distance
                    target = entry + reward_r * distance if direction == "long" else entry - reward_r * distance
                    quantity = min(cash * risk_fraction / max(distance, 1e-12), cash * .25 / entry)
                    fee = quantity * entry * fee_rate
                    if quantity > 0 and quantity * entry + fee <= cash:
                        cash -= quantity * entry + fee
                        entry_fee = fee
                        total_fees += fee
                        side = direction
                        entry_index = i
                    else:
                        quantity = 0.0
        else:
            active_bars += 1
            high, low, open_price = float(row.high), float(row.low), float(row.open)
            if side == "long":
                stop_hit, target_hit = low <= stop, high >= target
                exit_reason = "stop_loss" if stop_hit else "take_profit" if target_hit else None
                if exit_reason == "stop_loss":
                    raw_exit = min(open_price, stop)  # gap-through stop: fill at the worse open
                elif exit_reason == "take_profit":
                    raw_exit = max(open_price, target)
            else:
                stop_hit, target_hit = high >= stop, low <= target
                exit_reason = "stop_loss" if stop_hit else "take_profit" if target_hit else None
                if exit_reason == "stop_loss":
                    raw_exit = max(open_price, stop)
                elif exit_reason == "take_profit":
                    raw_exit = min(open_price, target)
            # Pessimistic stop-first resolution when both levels trade inside one OHLC bar.
            if exit_reason:
                exit_price = raw_exit * (1 - cost if side == "long" else 1 + cost)
                exit_fee = quantity * exit_price * fee_rate
                gross_pnl = quantity * (exit_price - entry) * (1 if side == "long" else -1)
                net_pnl = gross_pnl - entry_fee - exit_fee
                if side == "long":
                    cash += quantity * exit_price - exit_fee
                else:
                    cash += quantity * (2 * entry - exit_price) - exit_fee
                total_fees += exit_fee
                trades.append({
                    "side": side, "entry": entry, "exit": exit_price,
                    "quantity": quantity, "pnl": net_pnl, "gross_pnl": gross_pnl,
                    "fees": entry_fee + exit_fee, "exit_reason": exit_reason,
                    "bars_held": i - entry_index,
                })
                quantity = 0.0
                entry_fee = 0.0
                side = None
                entry_index = None

        mark = float(row.close)
        equity_curve.append(cash + (quantity * mark if side == "long" else
                              quantity * (2 * entry - mark) if side == "short" else 0.0))

    final_mark = float(close.iloc[-1])
    final_equity = cash + (quantity * final_mark if side == "long" else
                           quantity * (2 * entry - final_mark) if side == "short" else 0.0)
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
    first_close = float(close.iloc[start_index])
    buy_hold = (final_mark / first_close - 1) * 100 if first_close > 0 else 0.0

    return {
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
        "open_position_at_end": side is not None,
        "equity_curve": [round(float(value), 2) for value in equity_curve],
        "trade_log": trades,
        "parameters": {
            "fast_period": fast_period, "slow_period": slow_period,
            "rsi_long_min": rsi_long_min, "rsi_long_max": rsi_long_max,
            "rsi_short_min": rsi_short_min, "rsi_short_max": rsi_short_max,
            "stop_atr": stop_atr, "reward_r": reward_r,
        },
        "cost_assumptions": {
            "fee_rate_per_side": fee_rate, "spread_bps_per_side": spread_bps,
            "slippage_bps_per_side": slippage_bps,
            "estimated_round_trip_cost_bps": round(2 * (fee_rate * 10000 + spread_bps + slippage_bps), 3),
        },
        "execution_model": "Prior-completed-bar signal; next-bar close entry; OHLC intrabar stop/target; stop-first if both touched; gap-aware stop fills.",
        "note": "Historical OHLCV estimate with configured fees, spread and slippage. Intrabar order is unknown; conservative stop-first handling is used. Not a forecast or execution guarantee.",
    }
