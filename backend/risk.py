from dataclasses import dataclass
import math


@dataclass(frozen=True)
class RiskDecision:
    allowed: bool
    quantity: float
    risk_amount: float
    reason: str


def size_position(equity, entry, stop, risk_fraction=0.005,
                  max_exposure=0.25, current_exposure=0.0):
    """Fail-closed sizing: reject non-finite inputs and enforce risk + gross exposure caps."""
    values = (equity, entry, stop, risk_fraction, max_exposure, current_exposure)
    try:
        equity, entry, stop, risk_fraction, max_exposure, current_exposure = (
            float(value) for value in values
        )
    except (TypeError, ValueError, OverflowError):
        return RiskDecision(False, 0.0, 0.0, "Risk inputs must be finite numbers.")
    if not all(math.isfinite(value) for value in (
        equity, entry, stop, risk_fraction, max_exposure, current_exposure
    )):
        return RiskDecision(False, 0.0, 0.0, "Risk inputs must be finite numbers.")
    if equity <= 0 or entry <= 0 or stop <= 0:
        return RiskDecision(False, 0.0, 0.0, "Equity, entry and stop must be positive.")
    if not 0 < risk_fraction < 1:
        return RiskDecision(False, 0.0, 0.0, "Risk fraction must be between zero and one.")
    if not 0 < max_exposure < 1:
        return RiskDecision(False, 0.0, 0.0, "Maximum exposure must be between zero and one.")
    if current_exposure < 0:
        return RiskDecision(False, 0.0, 0.0, "Current exposure cannot be negative.")
    distance = abs(entry - stop)
    if not math.isfinite(distance) or distance <= 0:
        return RiskDecision(False, 0.0, 0.0, "Stop distance must be positive and finite.")
    risk_amount = equity * risk_fraction
    remaining_exposure = max(0.0, equity * max_exposure - current_exposure)
    quantity = min(risk_amount / distance, remaining_exposure / entry)
    if not math.isfinite(quantity) or quantity <= 0:
        return RiskDecision(False, 0.0, 0.0, "Portfolio exposure limit reached or sizing is invalid.")
    actual_risk = quantity * distance
    if not math.isfinite(actual_risk) or actual_risk > risk_amount * (1 + 1e-10):
        return RiskDecision(False, 0.0, 0.0, "Calculated risk exceeds the configured per-trade limit.")
    return RiskDecision(True, quantity, actual_risk, "Risk and portfolio exposure limits passed.")
