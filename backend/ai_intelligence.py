"""Deterministic evidence layer for QUANTFORGE's advisory AI committee.

This module never creates or executes orders. It reconciles model forecasts,
signal direction, calibration quality, historical evidence and committee output.
"""
from __future__ import annotations

import json
import math
from typing import Any


def _number(value: Any, default: float = 0.0) -> float:
    try:
        result = float(value)
        return result if math.isfinite(result) else default
    except (TypeError, ValueError):
        return default


def _direction(value: Any) -> str | None:
    text = str(value or "").strip().lower()
    if text in {"long", "buy", "bullish", "up", "alcista"}:
        return "up"
    if text in {"short", "sell", "bearish", "down", "bajista"}:
        return "down"
    return None


def parse_context(context: Any) -> dict:
    if isinstance(context, dict):
        return context
    if isinstance(context, str):
        try:
            value = json.loads(context)
            return value if isinstance(value, dict) else {"raw_context": context[:4000]}
        except (TypeError, ValueError):
            return {"raw_context": context[:4000]}
    return {}


def build_decision_intelligence(signals: list[dict], context: Any) -> dict:
    """Create an auditable evidence packet and flag conflicts without trading."""
    ctx = parse_context(context)
    forecast = ctx.get("predictive_model") or ctx.get("forecast") or {}
    forecast = forecast if isinstance(forecast, dict) else {}
    probability_up = _number(forecast.get("probability_up"), -1.0)
    probability_down = _number(forecast.get("probability_down"), -1.0)
    if probability_up < 0 and probability_down >= 0:
        probability_up = 1.0 - probability_down
    if probability_down < 0 and probability_up >= 0:
        probability_down = 1.0 - probability_up
    forecast_direction = _direction(forecast.get("model_direction"))
    if forecast_direction is None and probability_up >= 0:
        forecast_direction = "up" if probability_up >= .55 else "down" if probability_up <= .45 else None

    calibration = forecast.get("calibration_status", "not_provided")
    test_samples = int(max(0, _number(forecast.get("test_samples"), 0)))
    ece = _number(forecast.get("expected_calibration_error"), 1.0)
    drift = (forecast.get("drift") or {}).get("status", "unknown") if isinstance(forecast.get("drift"), dict) else "unknown"
    calibration_factor = 1.0
    calibration_notes = []
    if calibration in {"not_provided", "uncalibrated", None}:
        calibration_factor *= .75
        calibration_notes.append("No se ha aportado una calibración verificable.")
    if test_samples < 50:
        calibration_factor *= .75
        calibration_notes.append("Muestra de prueba inferior a 50 observaciones.")
    if ece > .15:
        calibration_factor *= .70
        calibration_notes.append("Error de calibración elevado.")
    elif ece > .08:
        calibration_factor *= .85
        calibration_notes.append("Calibración mejorable.")
    if drift == "high":
        calibration_factor *= .65
        calibration_notes.append("Deriva de datos alta; la fiabilidad puede haber cambiado.")
    elif drift == "moderate":
        calibration_factor *= .85
        calibration_notes.append("Deriva moderada de datos.")
    calibration_factor = max(.1, min(1.0, calibration_factor))

    conflicts = []
    opportunities = []
    evidence_rows = []
    for index, signal in enumerate(signals or []):
        if not isinstance(signal, dict):
            continue
        side = _direction(signal.get("side") or signal.get("direction"))
        confidence = max(0.0, min(1.0, _number(signal.get("confidence"), 0.0)))
        adjusted = confidence * calibration_factor
        if side and forecast_direction and side != forecast_direction:
            opposing_probability = probability_down if side == "up" else probability_up
            if opposing_probability >= .60:
                conflicts.append({
                    "type": "signal_forecast_disagreement",
                    "signal_index": index,
                    "symbol": signal.get("symbol"),
                    "signal_direction": side,
                    "forecast_direction": forecast_direction,
                    "opposing_probability": round(opposing_probability, 4),
                    "severity": "high" if opposing_probability >= .70 else "medium",
                })
        entry = _number(signal.get("price", signal.get("entry")), 0.0)
        stop = _number(signal.get("stop"), 0.0)
        target = _number(signal.get("target"), 0.0)
        risk = abs(entry - stop) if entry and stop else 0.0
        reward = abs(target - entry) if entry and target else 0.0
        rr = reward / risk if risk > 0 else 0.0
        eligible = bool(side and confidence >= .55 and adjusted >= .40 and rr >= 1.5)
        row = {
            "signal_index": index, "symbol": signal.get("symbol"),
            "strategy": signal.get("strategy"), "direction": side or "unknown",
            "raw_confidence": round(confidence, 4),
            "calibration_adjusted_confidence": round(adjusted, 4),
            "risk_reward_ratio": round(rr, 3) if risk else None,
            "opportunity_candidate": eligible,
        }
        evidence_rows.append(row)
        if eligible and not any(c["signal_index"] == index for c in conflicts):
            opportunities.append({**row, "status": "candidate_for_human_review"})

    historical = ctx.get("historical_scenarios") or ctx.get("scenarios") or {}
    strategy_stats = ctx.get("strategy_stats") or {}
    return {
        "status": "complete",
        "forecast": {
            "direction": forecast_direction,
            "probability_up": round(probability_up, 4) if 0 <= probability_up <= 1 else None,
            "probability_down": round(probability_down, 4) if 0 <= probability_down <= 1 else None,
            "horizon_bars": forecast.get("horizon_bars", forecast.get("forecast_horizon_bars")),
            "calibration_status": calibration,
            "test_samples": test_samples,
            "expected_calibration_error": round(ece, 4) if ece >= 0 else None,
            "drift_status": drift,
            "reliability_factor": round(calibration_factor, 4),
            "reliability_notes": calibration_notes,
        },
        "signals": evidence_rows,
        "contradictions": conflicts,
        "opportunity_candidates": opportunities,
        "historical_scenarios": historical,
        "strategy_evidence": strategy_stats,
        "committee_guidance": (
            "Human review required; resolve high-severity contradictions before considering any paper action."
            if conflicts else
            "Human review required; evidence packet is advisory and does not authorize an order."
        ),
        "safety": {
            "advisory_only": True,
            "paper_only": True,
            "risk_engine_override": False,
            "independent_provider_count": 1,
            "note": "The three committee perspectives use the same configured Gemini provider/model; they are not independent providers.",
        },
    }


def evaluate_committee_history(events: list[dict]) -> dict:
    reviews = []
    errors = 0
    for event in events or []:
        kind = event.get("kind")
        payload = event.get("payload") or {}
        if isinstance(payload, str):
            try:
                payload = json.loads(payload)
            except (TypeError, ValueError):
                payload = {}
        if kind == "ai_committee_review" and isinstance(payload, dict):
            reviews.append(payload)
        elif kind == "ai_committee_review_error":
            errors += 1
    completed = sum(int(_number(item.get("completed_reviews"), 0)) for item in reviews)
    expected = sum(int(_number(item.get("committee_size"), 3)) for item in reviews)
    return {
        "status": "complete" if reviews else "awaiting_reviews",
        "reviews_recorded": len(reviews),
        "perspective_completion_rate": round(completed / expected, 4) if expected else None,
        "failed_review_requests": errors,
        "latest_review": reviews[0] if reviews else None,
        "predictive_accuracy": {
            "status": "not_yet_measurable",
            "reason": "Las revisiones aún no están enlazadas a resultados futuros resueltos por horizonte; no se atribuye precisión sin esa evaluación.",
        },
        "policy": "No automatic strategy promotion; AI outputs remain advisory and paper-only.",
    }
