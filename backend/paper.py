from dataclasses import dataclass, asdict
from datetime import datetime, timezone, date
import math

from .engine import calculate_position_size


@dataclass
class Position:
    symbol: str
    side: str
    quantity: float
    entry: float
    stop: float
    target: float
    margin: float
    entry_fee: float
    opened_at: str
    strategy: str
    initial_stop: float | None = None
    best_price: float | None = None
    initial_stop_estimated: bool = False
    last_processed_bar: str | None = None

    def __post_init__(self):
        # Old snapshots stored only the current stop, which may already trail
        # through entry. Keep them loadable and mark the original R reference
        # as estimated rather than treating a profitable stop as the initial risk.
        if self.initial_stop is None:
            self.initial_stop = float(self.stop)
            self.initial_stop_estimated = True
        if self.side == "long" and self.initial_stop >= self.entry:
            self.initial_stop_estimated = True
        elif self.side == "short" and self.initial_stop <= self.entry:
            self.initial_stop_estimated = True
        if self.best_price is None:
            self.best_price = float(self.entry)


class PaperBroker:
    def __init__(self, balance=10000, fee_rate=.001, spread_bps=2, slippage_bps=3,
                 risk_fraction=.005, max_exposure=.25, max_daily_loss=.03, max_drawdown=.10):
        numeric = (balance, fee_rate, spread_bps, slippage_bps, risk_fraction,
                   max_exposure, max_daily_loss, max_drawdown)
        if not all(math.isfinite(float(value)) for value in numeric):
            raise ValueError("Paper broker configuration must contain finite numbers.")
        if balance <= 0 or min(fee_rate, spread_bps, slippage_bps) < 0:
            raise ValueError("Invalid paper broker balance or transaction costs.")
        if not 0 < risk_fraction < 1 or not 0 < max_exposure < 1:
            raise ValueError("Risk fraction and maximum exposure must be between zero and one.")
        if not 0 < max_daily_loss < 1 or not 0 < max_drawdown < 1:
            raise ValueError("Daily loss and drawdown limits must be between zero and one.")
        self.initial_balance = float(balance)
        self.cash = float(balance)
        self.fee = float(fee_rate)
        self.cost = (float(spread_bps) + float(slippage_bps)) / 10000
        self.risk_fraction = float(risk_fraction)
        self.max_exposure = float(max_exposure)
        self.max_daily_loss = float(max_daily_loss)
        self.max_drawdown = float(max_drawdown)
        self.positions = {}
        self.trades = []
        self.marks = {}
        self.consumed_signal_keys = []
        self.peak_equity = float(balance)
        self.day = datetime.now(timezone.utc).date()
        self.day_start_equity = float(balance)
        self.paused = False
        self.lock_reason = None

    @staticmethod
    def _finite_positive(value):
        try:
            number = float(value)
        except (TypeError, ValueError, OverflowError):
            return None
        return number if math.isfinite(number) and number > 0 else None

    def export_state(self):
        return {
            "version": 1, "initial_balance": self.initial_balance, "cash": self.cash,
            "positions": [asdict(p) for p in self.positions.values()],
            "trades": self.trades, "marks": self.marks,
            "consumed_signal_keys": self.consumed_signal_keys[-5000:],
            "peak_equity": self.peak_equity,
            "day": self.day.isoformat(), "day_start_equity": self.day_start_equity,
            "paused": self.paused, "lock_reason": self.lock_reason,
        }

    def restore_state(self, state):
        if not isinstance(state, dict) or state.get("version") != 1:
            raise ValueError("Unsupported paper broker snapshot.")
        cash = self._finite_positive(state.get("cash"))
        initial = self._finite_positive(state.get("initial_balance"))
        peak = self._finite_positive(state.get("peak_equity", initial))
        day_start = self._finite_positive(state.get("day_start_equity", initial))
        if cash is None or initial is None or peak is None or day_start is None:
            raise ValueError("Invalid persisted paper balance or risk baseline.")
        positions = {}
        for raw in state.get("positions", []):
            position = Position(**raw)
            numbers = (position.quantity, position.entry, position.stop, position.target,
                       position.margin, position.entry_fee, position.initial_stop,
                       position.best_price)
            if (not position.symbol or position.side not in ("long", "short")
                    or not all(math.isfinite(float(v)) for v in numbers)
                    or position.quantity <= 0 or position.entry <= 0
                    or position.stop <= 0 or position.target <= 0
                    or position.margin < 0 or position.entry_fee < 0):
                raise ValueError("Invalid persisted paper position.")
            if position.side == "long":
                if not position.entry < position.target or position.stop >= position.target:
                    raise ValueError("Persisted long position has invalid stop/target geometry.")
                if not position.initial_stop_estimated and not position.initial_stop < position.entry:
                    raise ValueError("Persisted long position has invalid initial stop geometry.")
            if position.side == "short":
                if not position.target < position.entry or position.stop <= position.target:
                    raise ValueError("Persisted short position has invalid stop/target geometry.")
                if not position.initial_stop_estimated and not position.initial_stop > position.entry:
                    raise ValueError("Persisted short position has invalid initial stop geometry.")
            if position.side == "long" and position.best_price < position.entry:
                raise ValueError("Persisted long position has invalid best price.")
            if position.side == "short" and position.best_price > position.entry:
                raise ValueError("Persisted short position has invalid best price.")
            positions[position.symbol] = position
        marks = {}
        for key, value in state.get("marks", {}).items():
            mark = self._finite_positive(value)
            if mark is None:
                raise ValueError("Invalid persisted market mark.")
            marks[str(key)] = mark
        self.cash = float(state["cash"])
        self.initial_balance = float(state["initial_balance"])
        self.positions = positions
        self.trades = list(state.get("trades", []))
        self.marks = marks
        self.consumed_signal_keys = list(dict.fromkeys(
            str(key) for key in state.get("consumed_signal_keys", []) if key
        ))[-5000:]
        self.peak_equity = float(state.get("peak_equity", initial))
        self.day = date.fromisoformat(state.get("day", datetime.now(timezone.utc).date().isoformat()))
        self.day_start_equity = float(state.get("day_start_equity", initial))
        self.paused = bool(state.get("paused", False))
        self.lock_reason = state.get("lock_reason")

    def _equity(self, marks=None):
        marks = self.marks if marks is None else marks
        total = self.cash
        for position in self.positions.values():
            px = marks.get(position.symbol, position.entry)
            if not math.isfinite(float(px)) or float(px) <= 0:
                return float("nan")
            direction = 1 if position.side == "long" else -1
            exit_px = px * (1 - self.cost if position.side == "long" else 1 + self.cost)
            gross = (exit_px - position.entry) * position.quantity * direction
            exit_fee = abs(exit_px * position.quantity) * self.fee
            total += position.margin + gross - exit_fee
        return total if math.isfinite(total) else float("nan")

    def risk_status(self):
        equity = self._equity()
        gross = sum(abs(self.marks.get(p.symbol, p.entry) * p.quantity)
                    for p in self.positions.values())
        denominator = max(equity, 1.0) if math.isfinite(equity) else 1.0
        today_loss = ((self.day_start_equity - equity) / max(self.day_start_equity, 1.0)
                      if math.isfinite(equity) else 1.0)
        drawdown = ((self.peak_equity - equity) / max(self.peak_equity, 1.0)
                    if math.isfinite(equity) else 1.0)
        return {
            "mode": "paper-only",
            "kill_switch_active": bool(self.paused or self.lock_reason),
            "paused": self.paused,
            "lock_reason": self.lock_reason,
            "equity": round(equity, 2) if math.isfinite(equity) else None,
            "gross_exposure": round(gross, 2),
            "gross_exposure_pct_equity": round(gross / denominator, 4),
            "risk_per_trade_pct_equity": self.risk_fraction,
            "max_exposure_pct_equity": self.max_exposure,
            "daily_loss_pct": round(max(0.0, today_loss), 4),
            "max_daily_loss_pct": self.max_daily_loss,
            "drawdown_pct": round(max(0.0, drawdown), 4),
            "max_drawdown_pct": self.max_drawdown,
            "open_positions": len(self.positions),
        }

    def valuation(self):
        self._check_limits()
        equity = self._equity()
        positions = []
        for p in self.positions.values():
            mark = float(self.marks.get(p.symbol, p.entry))
            direction = 1 if p.side == "long" else -1
            exit_px = mark * (1 - self.cost if p.side == "long" else 1 + self.cost)
            gross = (exit_px - p.entry) * p.quantity * direction
            exit_fee = abs(exit_px * p.quantity) * self.fee
            net = gross - exit_fee
            positions.append({
                "symbol": p.symbol, "side": p.side, "quantity": p.quantity,
                "entry": p.entry, "mark_price": mark, "unrealized_pnl": round(net, 2),
                "margin": round(p.margin, 2), "mark_source": "paper_broker_last_mark",
            })
        total_pnl = equity - self.initial_balance if math.isfinite(equity) else None
        return {
            "cash": round(self.cash, 2), "equity": round(equity, 2) if math.isfinite(equity) else None,
            "initial_balance": self.initial_balance, "total_pnl": round(total_pnl, 2) if total_pnl is not None else None,
            "total_return_pct": round(total_pnl / max(self.initial_balance, 1) * 100, 4) if total_pnl is not None else None,
            "unrealized_pnl": round(sum(p["unrealized_pnl"] for p in positions), 2),
            "open_positions": positions, "paused": self.paused, "lock_reason": self.lock_reason,
            "drawdown": round(max(0, (self.peak_equity - equity) / max(self.peak_equity, 1)), 4)
                if math.isfinite(equity) else None,
            "risk": self.risk_status(),
            "as_of": datetime.now(timezone.utc).isoformat(),
        }

    def state(self, marks=None):
        self._check_limits()
        equity = self._equity(marks)
        if math.isfinite(equity):
            self.peak_equity = max(self.peak_equity, equity)
        return {
            "cash": round(self.cash, 2), "equity": round(equity, 2) if math.isfinite(equity) else None,
            "initial_balance": self.initial_balance, "realized_trades": len(self.trades),
            "open_positions": [asdict(p) for p in self.positions.values()],
            "paused": self.paused, "lock_reason": self.lock_reason,
            "drawdown": round(max(0, (self.peak_equity - equity) / max(self.peak_equity, 1)), 4)
                if math.isfinite(equity) else None,
            "risk": self.risk_status(),
        }

    def open(self, signal, risk_scale=1.0, signal_key=None):
        self._check_limits()
        try:
            risk_scale = float(risk_scale)
        except (TypeError, ValueError, OverflowError):
            risk_scale = 0.0
        if not math.isfinite(risk_scale) or risk_scale <= 0:
            return {"opened": False, "reason": "Dynamic risk governor blocked this entry."}
        risk_scale = min(1.0, risk_scale)
        if self.paused or self.lock_reason:
            return {"opened": False, "reason": self.lock_reason or "Trading paused."}
        symbol = str(getattr(signal, "symbol", "") or "").strip()
        side = str(getattr(signal, "side", "") or "").lower()
        entry_raw = self._finite_positive(getattr(signal, "price", None))
        stop = self._finite_positive(getattr(signal, "stop", None))
        target = self._finite_positive(getattr(signal, "target", None))
        if not symbol or side not in ("long", "short") or None in (entry_raw, stop, target):
            return {"opened": False, "reason": "Signal has invalid symbol, side, entry, stop or target."}
        px = entry_raw * (1 + self.cost if side == "long" else 1 - self.cost)
        if not math.isfinite(px) or px <= 0:
            return {"opened": False, "reason": "Adjusted execution price is invalid."}
        if side == "long" and not stop < px < target:
            return {"opened": False, "reason": "Long signal requires stop < entry < target."}
        if side == "short" and not target < px < stop:
            return {"opened": False, "reason": "Short signal requires target < entry < stop."}
        if signal_key and str(signal_key) in self.consumed_signal_keys:
            return {"opened": False, "reason": "Signal already consumed for this completed candle."}
        if symbol in self.positions:
            return {"opened": False, "reason": "Position already open for this symbol."}
        equity = self._equity()
        if not math.isfinite(equity) or equity <= 0:
            self.paused = True
            self.lock_reason = "Invalid portfolio equity; emergency risk lock."
            return {"opened": False, "reason": self.lock_reason}
        current_exposure = sum(abs(self.marks.get(p.symbol, p.entry) * p.quantity)
                               for p in self.positions.values())
        if not math.isfinite(current_exposure):
            self.paused = True
            self.lock_reason = "Invalid portfolio exposure; emergency risk lock."
            return {"opened": False, "reason": self.lock_reason}
        decision = calculate_position_size(equity, px, stop, self.risk_fraction * risk_scale,
                                 self.max_exposure, current_exposure)
        if not decision.allowed:
            return {"opened": False, "reason": decision.reason}
        quantity = decision.quantity
        margin = quantity * px
        fee = margin * self.fee
        if not all(math.isfinite(v) for v in (quantity, margin, fee)) or quantity <= 0:
            return {"opened": False, "reason": "Calculated position size is invalid."}
        if margin + fee > self.cash:
            return {"opened": False, "reason": "Insufficient cash for 1x simulated margin."}
        self.cash -= margin + fee
        self.positions[symbol] = Position(
            symbol, side, quantity, px, stop, target, margin, fee,
            datetime.now(timezone.utc).isoformat(), str(getattr(signal, "strategy", "unknown")),
            initial_stop=stop, best_price=px, initial_stop_estimated=False
        )
        self.marks[symbol] = px
        if signal_key:
            self.consumed_signal_keys.append(str(signal_key))
            self.consumed_signal_keys = self.consumed_signal_keys[-5000:]
        return {"opened": True, "quantity": quantity, "execution_price": px,
                "risk": decision.risk_amount, "risk_scale": risk_scale,
                "risk_pct_equity": decision.risk_amount / equity,
                "gross_exposure_pct_equity": (current_exposure + margin) / equity}

    def tighten_stop(self, symbol, candidate_stop, price):
        p = self.positions.get(symbol)
        if not p:
            return {"updated": False, "reason": "No open position."}
        candidate = self._finite_positive(candidate_stop)
        price = self._finite_positive(price)
        if candidate is None or price is None:
            return {"updated": False, "reason": "Stop and mark must be positive finite prices."}
        if p.side == "long" and p.stop < candidate < price:
            p.stop = candidate
            return {"updated": True, "stop": p.stop}
        if p.side == "short" and price < candidate < p.stop:
            p.stop = candidate
            return {"updated": True, "stop": p.stop}
        return {"updated": False, "stop": p.stop,
                "reason": "Trailing stop cannot loosen or cross the current mark."}

    def mark(self, symbol, price):
        p = self.positions.get(symbol)
        if not p:
            return None
        mark = self._finite_positive(price)
        if mark is None:
            return {"closed": False, "reason": "Invalid market mark; position left unchanged."}
        self.marks[symbol] = mark
        stop = mark <= p.stop if p.side == "long" else mark >= p.stop
        target = mark >= p.target if p.side == "long" else mark <= p.target
        if stop or target:
            return self.close(symbol, mark, "stop" if stop else "target")
        self._check_limits()
        return None

    def close(self, symbol, price, reason="manual"):
        exit_reference = self._finite_positive(price)
        if exit_reference is None:
            return {"closed": False, "reason": "Invalid exit price; position left unchanged."}
        p = self.positions.get(symbol)
        if not p:
            return {"closed": False, "reason": "No open position."}
        exit_px = exit_reference * (1 - self.cost if p.side == "long" else 1 + self.cost)
        gross = (exit_px - p.entry) * p.quantity * (1 if p.side == "long" else -1)
        exit_fee = abs(exit_px * p.quantity) * self.fee
        pnl = gross - p.entry_fee - exit_fee
        if not all(math.isfinite(v) for v in (exit_px, gross, exit_fee, pnl)):
            return {"closed": False, "reason": "Exit valuation is invalid; position left unchanged."}
        self.positions.pop(symbol, None)
        self.marks.pop(symbol, None)
        self.cash += p.margin + gross - exit_fee
        trade = {
            "symbol": symbol, "side": p.side, "strategy": p.strategy,
            "quantity": p.quantity, "entry": p.entry, "exit": exit_px,
            "gross_pnl": gross, "fees": p.entry_fee + exit_fee, "pnl": pnl,
            "reason": reason, "closed_at": datetime.now(timezone.utc).isoformat(),
        }
        self.trades.append(trade)
        self._check_limits()
        return {"closed": True, **trade}

    def release_drawdown_lock(self, acknowledged=False):
        """Explicitly release a latched drawdown lock only after a safe recovery.

        This is deliberately not automatic. The operator must acknowledge the
        release, all positions must be flat, equity must recover below 80% of
        the configured drawdown threshold, and the daily-loss limit must not
        currently be breached. Risk limits and the historical equity peak are
        never reset by this operation.
        """
        if not acknowledged:
            return {"released": False, "reason": "Explicit operator acknowledgement is required."}
        # Refresh the UTC-day baseline and re-evaluate hard limits before
        # considering a release; a same-day daily-loss lock cannot be bypassed.
        self._check_limits()
        if self.lock_reason != "Maximum drawdown reached.":
            return {"released": False, "reason": "No recoverable drawdown lock is active."}
        if self.positions:
            return {"released": False, "reason": "Close all paper positions before reviewing drawdown recovery."}
        equity = self._equity()
        if not math.isfinite(equity) or equity <= 0:
            return {"released": False, "reason": "Portfolio equity is invalid; emergency lock remains active."}
        drawdown = (self.peak_equity - equity) / max(self.peak_equity, 1.0)
        daily_loss = (self.day_start_equity - equity) / max(self.day_start_equity, 1.0)
        if drawdown >= self.max_drawdown * 0.80:
            return {"released": False, "reason": "Equity has not recovered below 80% of the configured drawdown limit.",
                    "drawdown_pct": round(max(0.0, drawdown), 4)}
        if daily_loss >= self.max_daily_loss:
            return {"released": False, "reason": "Daily loss lock must clear at the next UTC day before drawdown release.",
                    "daily_loss_pct": round(max(0.0, daily_loss), 4)}
        self.lock_reason = None
        return {"released": True, "reason": "Drawdown lock explicitly released after verified recovery.",
                "equity": round(equity, 2), "drawdown_pct": round(max(0.0, drawdown), 4),
                "risk_limits_unchanged": True}

    def _check_limits(self):
        today = datetime.now(timezone.utc).date()
        equity = self._equity()
        if not math.isfinite(equity) or equity <= 0:
            self.paused = True
            self.lock_reason = "Invalid portfolio equity; emergency risk lock."
            return
        if today != self.day:
            self.day, self.day_start_equity = today, equity
            if self.lock_reason == "Daily loss limit reached.":
                self.lock_reason = None
        self.peak_equity = max(self.peak_equity, equity)
        daily = (self.day_start_equity - equity) / max(self.day_start_equity, 1)
        drawdown = (self.peak_equity - equity) / max(self.peak_equity, 1)
        if daily >= self.max_daily_loss:
            self.lock_reason = "Daily loss limit reached."
        elif drawdown >= self.max_drawdown:
            self.lock_reason = "Maximum drawdown reached."
