"""Shared deterministic signal and execution primitives for Paper Trading and research."""
from __future__ import annotations

import math
from dataclasses import replace

from .strategies import generate_all_signals, rank_strategy_candidates
from .position_intelligence import resolve_bar_exit
from .risk import size_position


def rank_candidates(signals, regime="unknown", volatility_regime="stable",
                    regime_confidence=0.0):
    """One ranking implementation used by the live pipeline and historical engine."""
    return rank_strategy_candidates(signals, regime, volatility_regime, regime_confidence)


def generate_ranked_candidates(frame, symbol, regime="unknown",
                                volatility_regime="stable", regime_confidence=0.0):
    signals = generate_all_signals(frame, symbol)
    ranked, report = rank_candidates(
        signals, regime, volatility_regime, regime_confidence
    )
    return signals, ranked, report


def rebase_signal(signal, execution_reference, atr_value, max_distance_atr=0.5):
    """Move a completed-bar signal to a fresh quote only within a bounded ATR drift."""
    try:
        price = float(execution_reference)
        reference = float(signal.price)
        volatility = float(atr_value)
        limit = float(max_distance_atr)
    except (TypeError, ValueError, OverflowError):
        return None, "Invalid signal or execution reference."
    if not all(math.isfinite(x) and x > 0 for x in (price, reference, volatility)):
        return None, "Signal or execution reference is non-finite or non-positive."
    if not math.isfinite(limit) or limit <= 0:
        return None, "Maximum entry drift must be positive and finite."
    drift_atr = abs(price - reference) / volatility
    if drift_atr > limit:
        return None, f"Price drift {drift_atr:.3f} ATR exceeds {limit:.3f} ATR."
    shift = price - reference
    adjusted = replace(signal, price=price, stop=float(signal.stop)+shift,
                       target=float(signal.target)+shift)
    if adjusted.side == "long" and not adjusted.stop < price < adjusted.target:
        return None, "Rebased long stop/target geometry is invalid."
    if adjusted.side == "short" and not adjusted.target < price < adjusted.stop:
        return None, "Rebased short stop/target geometry is invalid."
    return adjusted, None


def calculate_position_size(equity, entry, stop, risk_fraction,
                            max_exposure=0.25, current_exposure=0.0):
    """Single fail-closed position sizing primitive shared with PaperBroker."""
    return size_position(equity, entry, stop, risk_fraction,
                         max_exposure, current_exposure)


def resolve_exit(position, open_price, high_price, low_price):
    """Single conservative completed-OHLC stop/target resolver."""
    return resolve_bar_exit(position, open_price, high_price, low_price)
