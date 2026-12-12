"""Deterministic, paper-only position protection and diagnostics."""
from __future__ import annotations

import math
from datetime import datetime, timezone


def _positive(value):
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return number if math.isfinite(number) and number > 0 else None


def assess_position(position, mark, atr_value=None, now=None):
    """Return position health metrics and a stop proposal that can only tighten.

    Protection policy:
    - At +1R, move the stop to entry (break-even).
    - At +1.5R, trail from the best observed favourable price by 2 ATR.
    - Never loosen a stop, cross the current mark, or infer an exit from stale data.
    """
    entry = _positive(getattr(position, "entry", None))
    stop = _positive(getattr(position, "stop", None))
    target = _positive(getattr(position, "target", None))
    initial_stop = _positive(getattr(position, "initial_stop", None)) or stop
    mark_value = _positive(mark)
    if entry is None or stop is None or target is None or initial_stop is None or mark_value is None:
        return {"symbol": getattr(position, "symbol", None), "status": "invalid_data",
                "proposed_stop": None, "r_multiple": None}

    side = str(getattr(position, "side", "")).lower()
    if side not in {"long", "short"}:
        return {"symbol": getattr(position, "symbol", None), "status": "invalid_data",
                "proposed_stop": None, "r_multiple": None}
    direction = 1.0 if side == "long" else -1.0
    initial_risk = abs(entry - initial_stop)
    estimated_risk_reference = bool(getattr(position, "initial_stop_estimated", False))
    if (initial_risk <= 0 and not estimated_risk_reference) or not math.isfinite(initial_risk):
        return {"symbol": getattr(position, "symbol", None), "status": "invalid_data",
                "proposed_stop": None, "r_multiple": None}
    r_multiple = None if estimated_risk_reference else ((mark_value - entry) * direction) / initial_risk
    best = _positive(getattr(position, "best_price", None)) or entry
    atr = _positive(atr_value)
    candidate = None
    stage = "legacy_monitoring" if estimated_risk_reference else "risk_open"
    if estimated_risk_reference:
        # Preserve the former 2-ATR trailing behaviour until a reliable initial
        # stop exists; never invent an R multiple for a legacy position.
        favourable = (mark_value - entry) * direction
        if atr is not None and favourable >= 2.0 * atr:
            stage = "legacy_volatility_trailing"
            candidate = best - 2.0 * atr if side == "long" else best + 2.0 * atr
    else:
        if r_multiple >= 1.0:
            stage = "break_even_armed"
            candidate = entry
        if r_multiple >= 1.5 and atr is not None:
            stage = "volatility_trailing"
            trail = best - 2.0 * atr if side == "long" else best + 2.0 * atr
            candidate = max(entry, trail) if side == "long" else min(entry, trail)

    # A proposal is emitted only when it tightens the existing stop and stays
    # strictly on the safe side of the current market mark.
    if candidate is not None:
        if side == "long" and not (stop < candidate < mark_value):
            candidate = None
        elif side == "short" and not (mark_value < candidate < stop):
            candidate = None

    stop_distance = abs(mark_value - stop) / mark_value
    target_distance = abs(target - mark_value) / mark_value
    if side == "long":
        reward_left = max(0.0, target - mark_value)
        risk_left = max(0.0, mark_value - stop)
    else:
        reward_left = max(0.0, mark_value - target)
        risk_left = max(0.0, stop - mark_value)
    remaining_rr = reward_left / risk_left if risk_left > 0 else None

    opened_at = getattr(position, "opened_at", None)
    age_minutes = None
    if opened_at:
        try:
            opened = datetime.fromisoformat(str(opened_at).replace("Z", "+00:00"))
            if opened.tzinfo is None:
                opened = opened.replace(tzinfo=timezone.utc)
            current = now or datetime.now(timezone.utc)
            age_minutes = max(0.0, (current - opened).total_seconds() / 60.0)
        except (TypeError, ValueError):
            age_minutes = None

    return {
        "symbol": getattr(position, "symbol", None),
        "side": side,
        "status": "protected" if stage != "risk_open" else "monitoring",
        "management_stage": stage,
        "entry": entry,
        "mark_price": mark_value,
        "stop": stop,
        "target": target,
        "initial_stop": initial_stop,
        "initial_risk_per_unit": None if estimated_risk_reference else round(initial_risk, 8),
        "risk_reference_quality": "estimated_legacy_stop" if estimated_risk_reference else "original_stop",
        "r_multiple": round(r_multiple, 4) if r_multiple is not None else None,
        "stop_distance_pct": round(stop_distance, 6),
        "target_distance_pct": round(target_distance, 6),
        "remaining_reward_to_risk": round(remaining_rr, 4) if remaining_rr is not None else None,
        "age_minutes": round(age_minutes, 2) if age_minutes is not None else None,
        "proposed_stop": round(candidate, 8) if candidate is not None else None,
        "atr_used": atr,
        "best_price": best,
    }


def resolve_bar_exit(position, open_price, high_price, low_price):
    """Resolve stop/target touches from one completed OHLC bar, pessimistically.

    A stop wins if both stop and target trade in the same bar. Gap-through stops
    fill at the worse opening price; favourable target gaps fill at the open.
    Invalid OHLC data never produces an exit.
    """
    open_value = _positive(open_price)
    high_value = _positive(high_price)
    low_value = _positive(low_price)
    stop = _positive(getattr(position, "stop", None))
    target = _positive(getattr(position, "target", None))
    side = str(getattr(position, "side", "")).lower()
    if (None in (open_value, high_value, low_value, stop, target)
            or side not in {"long", "short"}
            or low_value > high_value
            or not low_value <= open_value <= high_value):
        return {"status": "invalid_data", "reason": "Invalid completed OHLC bar or position levels.", "price": None}

    if side == "long":
        stop_hit = low_value <= stop
        target_hit = high_value >= target
        if stop_hit:
            return {"status": "exit", "reason": "stop", "price": min(open_value, stop)}
        if target_hit:
            return {"status": "exit", "reason": "target", "price": max(open_value, target)}
    else:
        stop_hit = high_value >= stop
        target_hit = low_value <= target
        if stop_hit:
            return {"status": "exit", "reason": "stop", "price": max(open_value, stop)}
        if target_hit:
            return {"status": "exit", "reason": "target", "price": min(open_value, target)}
    return {"status": "no_exit", "reason": None, "price": None}
