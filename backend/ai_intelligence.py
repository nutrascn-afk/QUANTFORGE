"""Deterministic evidence layer for QUANTFORGE's advisory AI committee.

This module never creates or executes orders. It reconciles model forecasts,
signal direction, calibration quality, historical evidence and committee output.
"""
from __future__ import annotations

import json
import math
from typing import Any

from .ai_committee import parse_committee_report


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


def _forecast_for_signal(signal: dict, context: dict) -> tuple[dict, dict | None]:
    """Return only the forecast bound to this symbol and completed-bar timestamp."""
    evidence = context.get("candidate_evidence")
    if isinstance(evidence, list):
        symbol = str(signal.get("symbol") or "")
        data_as_of = signal.get("data_as_of")
        if not symbol or not data_as_of:
            return {}, None
        matches = [item for item in evidence if isinstance(item, dict)
                   and str(item.get("symbol") or "") == symbol
                   and str(item.get("data_as_of") or "") == str(data_as_of)]
        if len(matches) != 1:
            return {}, None
        item = matches[0]
        specialists = item.get("specialists") if isinstance(item.get("specialists"), dict) else {}
        forecast = specialists.get("predictive_model")
        return (forecast if isinstance(forecast, dict) else {}), item
    forecast = context.get("predictive_model") or context.get("forecast") or {}
    if not isinstance(forecast, dict):
        return {}, None
    # Backward compatibility for the original single-forecast API, whose
    # payloads predate the explicit status field.
    if forecast and "status" not in forecast:
        forecast = {**forecast, "status": "complete"}
    return forecast, None


def _forecast_reliability(forecast: dict) -> tuple[float, list[str]]:
    if not forecast or forecast.get("status") != "complete":
        return 0.75, ["No hay una previsión predictiva completa vinculada a esta señal."]
    calibration = forecast.get("calibration_status", "not_provided")
    test_samples = int(max(0, _number(forecast.get("test_samples"), 0)))
    ece = _number(forecast.get("expected_calibration_error"), 1.0)
    drift = (forecast.get("drift") or {}).get("status", "unknown") if isinstance(forecast.get("drift"), dict) else "unknown"
    factor = 1.0
    notes = []
    if calibration in {"not_provided", "uncalibrated", None}:
        factor *= 0.75
        notes.append("No se ha aportado una calibración verificable.")
    if test_samples < 50:
        factor *= 0.75
        notes.append("Muestra de prueba inferior a 50 observaciones.")
    if ece > 0.15:
        factor *= 0.70
        notes.append("Error de calibración elevado.")
    elif ece > 0.08:
        factor *= 0.85
        notes.append("Calibración mejorable.")
    if drift == "high":
        factor *= 0.65
        notes.append("Deriva de datos alta; la fiabilidad puede haber cambiado.")
    elif drift == "moderate":
        factor *= 0.85
        notes.append("Deriva moderada de datos.")
    return max(0.1, min(1.0, factor)), notes


def build_decision_intelligence(signals: list[dict], context: Any) -> dict:
    """Create per-symbol, timestamp-bound evidence and flag conflicts without trading."""
    ctx = parse_context(context)
    conflicts = []
    opportunities = []
    evidence_rows = []
    forecasts = []
    matched_forecasts = 0

    for index, signal in enumerate(signals or []):
        if not isinstance(signal, dict):
            continue
        side = _direction(signal.get("side") or signal.get("direction"))
        confidence = max(0.0, min(1.0, _number(signal.get("confidence"), 0.0)))
        forecast, evidence = _forecast_for_signal(signal, ctx)
        has_forecast = forecast.get("status") == "complete"
        matched_forecasts += int(has_forecast)
        probability_up = _number(forecast.get("probability_up"), -1.0) if has_forecast else -1.0
        probability_down = _number(forecast.get("probability_down"), -1.0) if has_forecast else -1.0
        if probability_up < 0 and 0 <= probability_down <= 1:
            probability_up = 1.0 - probability_down
        if probability_down < 0 and 0 <= probability_up <= 1:
            probability_down = 1.0 - probability_up
        if not 0 <= probability_up <= 1:
            probability_up = -1.0
        if not 0 <= probability_down <= 1:
            probability_down = 1.0 - probability_up if probability_up >= 0 else -1.0
        forecast_direction = _direction(forecast.get("model_direction")) if has_forecast else None
        if forecast_direction is None and probability_up >= 0:
            forecast_direction = "up" if probability_up >= .55 else "down" if probability_up <= .45 else None
        reliability, reliability_notes = _forecast_reliability(forecast)
        adjusted = confidence * reliability

        conflict = None
        if side and forecast_direction and side != forecast_direction:
            opposing_probability = probability_down if side == "up" else probability_up
            if opposing_probability >= 0.60:
                conflict = {
                    "type": "signal_forecast_disagreement",
                    "signal_index": index,
                    "symbol": signal.get("symbol"),
                    "signal_direction": side,
                    "forecast_direction": forecast_direction,
                    "opposing_probability": round(opposing_probability, 4),
                    "severity": "high" if opposing_probability >= 0.70 else "medium",
                    "data_as_of": (evidence or {}).get("data_as_of", signal.get("data_as_of")),
                }
                conflicts.append(conflict)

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
            "data_as_of": (evidence or {}).get("data_as_of", signal.get("data_as_of")),
            "forecast_status": forecast.get("status", "unavailable"),
            "forecast_direction": forecast_direction,
            "probability_up": round(probability_up, 4) if probability_up >= 0 else None,
            "probability_down": round(probability_down, 4) if probability_down >= 0 else None,
            "raw_confidence": round(confidence, 4),
            "calibration_adjusted_confidence": round(adjusted, 4),
            "reliability_factor": round(reliability, 4),
            "reliability_notes": reliability_notes,
            "risk_reward_ratio": round(rr, 3) if risk else None,
            "opportunity_candidate": eligible and conflict is None,
        }
        evidence_rows.append(row)
        if row["opportunity_candidate"]:
            opportunities.append({**row, "status": "candidate_for_human_review"})
        if has_forecast:
            forecasts.append({
                "symbol": signal.get("symbol"),
                "data_as_of": (evidence or {}).get("data_as_of", signal.get("data_as_of")),
                "market": (evidence or {}).get("market"),
                "direction": forecast_direction,
                "probability_up": round(probability_up, 4) if probability_up >= 0 else None,
                "probability_down": round(probability_down, 4) if probability_down >= 0 else None,
                "horizon_bars": forecast.get("horizon_bars", forecast.get("forecast_horizon_bars")),
                "calibration_status": forecast.get("calibration_status", "not_provided"),
                "test_samples": int(max(0, _number(forecast.get("test_samples"), 0))),
                "expected_calibration_error": _number(forecast.get("expected_calibration_error"), 1.0),
                "drift_status": (forecast.get("drift") or {}).get("status", "unknown") if isinstance(forecast.get("drift"), dict) else "unknown",
                "reliability_factor": round(reliability, 4),
                "reliability_notes": reliability_notes,
                "forecast_quality": forecast.get("forecast_quality"),
                "out_of_sample_accuracy": forecast.get("out_of_sample_accuracy"),
                "out_of_sample_brier": forecast.get("out_of_sample_brier"),
            })

    historical = ctx.get("historical_scenarios") or ctx.get("scenarios") or {}
    strategy_stats = ctx.get("strategy_stats") or {}
    if forecasts:
        primary_forecast = forecasts[0]
    else:
        primary_forecast = {
            "direction": None, "probability_up": None, "probability_down": None,
            "calibration_status": "unavailable", "reliability_factor": 0.75,
            "reliability_notes": ["No hay previsiones vinculadas a las señales revisadas."],
        }
    evidence_coverage = matched_forecasts / max(1, len([s for s in (signals or []) if isinstance(s, dict)]))
    return {
        "status": "complete" if evidence_coverage >= 1.0 and forecasts else "partial",
        "forecast": primary_forecast,
        "forecasts": forecasts,
        "forecast_evidence_coverage": round(evidence_coverage, 4),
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
            "note": "The three committee perspectives use the same configured Gemini provider/model; they are not three independent providers.",
        },
    }


def evaluate_committee_history(events: list[dict]) -> dict:
    """Count manual and scheduled committee reviews with their actual perspectives."""
    reviews = []
    errors = 0
    review_kinds = {"ai_committee_review", "ai_auto_committee_review"}
    error_kinds = {"ai_committee_review_error", "ai_auto_committee_review_error"}
    for event in events or []:
        kind = event.get("kind")
        payload = _event_payload(event)
        if kind in review_kinds and isinstance(payload, dict):
            reviews.append(payload)
        elif kind in error_kinds:
            errors += 1
    completed = 0
    expected = 0
    for item in reviews:
        gemini = item.get("gemini") if isinstance(item.get("gemini"), dict) else {}
        completed += int(max(0, _number(
            item.get("completed_reviews", gemini.get("completed_reviews")), 0)))
        expected += int(max(0, _number(
            item.get("committee_size", gemini.get("committee_size")), 3)))
    return {
        "status": "complete" if reviews else "awaiting_reviews",
        "reviews_recorded": len(reviews),
        "perspective_completion_rate": round(completed / expected, 4) if expected else None,
        "failed_review_requests": errors,
        "latest_review": reviews[0] if reviews else None,
        "predictive_accuracy": evaluate_forecast_history(events),
        "policy": "No automatic strategy promotion; AI outputs remain advisory and paper-only.",
    }


_TIMEFRAME_SECONDS = {
    "1m": 60, "5m": 300, "15m": 900, "30m": 1800,
    "1h": 3600, "4h": 14400, "1d": 86400,
}


def _event_payload(event: dict) -> dict:
    payload = event.get("payload") or {}
    if isinstance(payload, str):
        try:
            payload = json.loads(payload)
        except (TypeError, ValueError):
            return {}
    return payload if isinstance(payload, dict) else {}


def record_and_resolve_forecasts(store, symbol: str, market: str, timeframe: str,
                                 data_as_of: str, close_price: float,
                                 forecast: dict, price_history: list[dict] | None = None) -> dict:
    """Persist each completed-bar forecast once and resolve it after its horizon."""
    from datetime import datetime

    try:
        current_ts = datetime.fromisoformat(str(data_as_of).replace("Z", "+00:00"))
        price = float(close_price)
    except (TypeError, ValueError):
        return {"recorded": False, "resolved": 0, "reason": "invalid_timestamp_or_price"}
    if not math.isfinite(price) or price <= 0:
        return {"recorded": False, "resolved": 0, "reason": "invalid_price"}

    recent = store.recent(5000)
    existing = set()
    resolved_ids = set()
    pending = []
    for event in recent:
        payload = _event_payload(event)
        if event.get("kind") == "predictive_forecast":
            key = (payload.get("symbol"), payload.get("timeframe"), payload.get("data_as_of"))
            existing.add(key)
            pending.append((event.get("id"), payload))
        elif event.get("kind") == "predictive_forecast_resolved":
            resolved_ids.add(payload.get("forecast_event_id"))

    recorded = False
    if isinstance(forecast, dict) and forecast.get("status") == "complete":
        probability = _number(forecast.get("probability_up"), -1)
        horizon = int(max(1, _number(forecast.get("horizon_bars"), 5)))
        key = (symbol, timeframe, str(data_as_of))
        if 0 <= probability <= 1 and key not in existing:
            store.log("predictive_forecast", {
                "symbol": symbol, "market": market, "timeframe": timeframe,
                "data_as_of": str(data_as_of), "price": price,
                "probability_up": probability, "horizon_bars": horizon,
                "model_direction": forecast.get("model_direction"),
                "calibration_status": forecast.get("calibration_status"),
                "out_of_sample_accuracy": forecast.get("out_of_sample_accuracy"),
                "out_of_sample_brier": forecast.get("out_of_sample_brier"),
                "expected_calibration_error": forecast.get("expected_calibration_error"),
                "forecast_quality": forecast.get("forecast_quality"),
                "expected_return_pct": forecast.get("expected_return_pct"),
                "return_interval_pct": forecast.get("return_interval_pct"),
                "uncertainty": forecast.get("uncertainty"),
                "invalidation": forecast.get("invalidation"),
            })
            recorded = True

    resolved = 0
    seconds = _TIMEFRAME_SECONDS.get(timeframe)
    if seconds:
        for event_id, payload in pending:
            if event_id in resolved_ids or payload.get("symbol") != symbol or payload.get("timeframe") != timeframe:
                continue
            try:
                issued = datetime.fromisoformat(str(payload["data_as_of"]).replace("Z", "+00:00"))
                horizon = int(payload.get("horizon_bars", 5))
                target_ts = issued.timestamp() + horizon * seconds
                if current_ts.timestamp() < target_ts:
                    continue
                initial = float(payload["price"])
                probability = float(payload["probability_up"])
                if initial <= 0 or not (0 <= probability <= 1):
                    continue
                outcome_price = price
                outcome_ts = str(data_as_of)
                if price_history:
                    candidates = []
                    for sample in price_history:
                        try:
                            sample_ts = datetime.fromisoformat(str(sample["ts"]).replace("Z", "+00:00"))
                            sample_price = float(sample["close"])
                            if target_ts <= sample_ts.timestamp() <= current_ts.timestamp() and sample_price > 0:
                                candidates.append((sample_ts, sample_price))
                        except (KeyError, TypeError, ValueError):
                            continue
                    if not candidates:
                        continue
                    sample_ts, outcome_price = min(candidates, key=lambda item: item[0])
                    outcome_ts = sample_ts.isoformat()
            except (KeyError, TypeError, ValueError):
                continue
            actual_up = outcome_price > initial
            actual_return_pct = (outcome_price / initial - 1.0) * 100.0
            resolved_payload = {
                "forecast_event_id": event_id, "symbol": symbol,
                "market": payload.get("market"), "timeframe": timeframe,
                "issued_at": payload.get("data_as_of"), "resolved_at": outcome_ts,
                "horizon_bars": horizon, "entry_price": initial, "exit_price": outcome_price,
                "probability_up": probability, "actual_up": actual_up,
                "actual_return_pct": round(actual_return_pct, 6),
                "brier_score": (probability - float(actual_up)) ** 2,
                "correct_direction": (probability >= .5) == actual_up,
            }
            expected_return = _number(payload.get("expected_return_pct"), float("nan"))
            interval = payload.get("return_interval_pct")
            if math.isfinite(expected_return):
                resolved_payload["expected_return_pct"] = expected_return
                resolved_payload["absolute_return_error_pct"] = abs(expected_return - actual_return_pct)
            if isinstance(interval, dict):
                lower = _number(interval.get("q10"), float("nan"))
                upper = _number(interval.get("q90"), float("nan"))
                if math.isfinite(lower) and math.isfinite(upper) and lower <= upper:
                    resolved_payload["interval_covered"] = lower <= actual_return_pct <= upper
            store.log("predictive_forecast_resolved", resolved_payload)
            resolved += 1
    return {"recorded": recorded, "resolved": resolved, "status": "ok"}


def evaluate_forecast_history(events: list[dict]) -> dict:
    """Evaluate prospective, horizon-resolved forecasts; never substitute training scores."""
    resolved = []
    for event in events or []:
        if event.get("kind") == "predictive_forecast_resolved":
            payload = _event_payload(event)
            if 0 <= _number(payload.get("probability_up"), -1) <= 1 and isinstance(payload.get("actual_up"), bool):
                resolved.append(payload)
    count = len(resolved)
    if not count:
        return {
            "status": "collecting_outcomes", "resolved_forecasts": 0,
            "accuracy": None, "brier_score": None, "expected_calibration_error": None,
            "note": "No hay previsiones prospectivas resueltas todavía. Las métricas OOS del modelo no sustituyen esta evaluación en producción.",
        }
    probabilities = [_number(x.get("probability_up")) for x in resolved]
    outcomes = [float(x["actual_up"]) for x in resolved]
    brier = sum((p-y)**2 for p,y in zip(probabilities,outcomes))/count
    accuracy = sum((p >= .5) == bool(y) for p,y in zip(probabilities,outcomes))/count
    return_errors = [_number(x.get("absolute_return_error_pct"), float("nan")) for x in resolved]
    return_errors = [value for value in return_errors if math.isfinite(value)]
    interval_rows = [x for x in resolved if isinstance(x.get("interval_covered"), bool)]
    bins = []
    for lower in (0.0, .2, .4, .6, .8):
        upper = lower + .2
        indexes = [i for i,p in enumerate(probabilities) if lower <= p < upper or (upper == 1 and p == 1)]
        if indexes:
            mean_p = sum(probabilities[i] for i in indexes)/len(indexes)
            observed = sum(outcomes[i] for i in indexes)/len(indexes)
            bins.append({"lower":lower,"upper":upper,"samples":len(indexes),
                         "mean_probability":round(mean_p,4),"observed_frequency":round(observed,4)})
    ece = sum(b["samples"]*abs(b["mean_probability"]-b["observed_frequency"]) for b in bins)/count
    by_market = {}
    for item in resolved:
        key = item.get("market") or "unknown"
        group = by_market.setdefault(key, {"count":0,"correct":0,"brier_sum":0.0})
        group["count"] += 1
        group["correct"] += int(bool(item.get("correct_direction")))
        group["brier_sum"] += _number(item.get("brier_score"))
    for group in by_market.values():
        group["accuracy"] = round(group["correct"]/group["count"],4)
        group["brier_score"] = round(group["brier_sum"]/group["count"],4)
        del group["correct"], group["brier_sum"]
    return {
        "status": "provisional" if count < 100 else "measured",
        "resolved_forecasts": count, "accuracy": round(accuracy,4),
        "brier_score": round(brier,4), "expected_calibration_error": round(ece,4),
        "mean_absolute_return_error_pct": round(sum(return_errors)/len(return_errors),4) if return_errors else None,
        "return_error_samples": len(return_errors),
        "q10_q90_interval_coverage": round(sum(bool(x["interval_covered"]) for x in interval_rows)/len(interval_rows),4) if interval_rows else None,
        "interval_samples": len(interval_rows),
        "calibration_bins": bins, "by_market": by_market,
        "warning": "La precisión y calibración son retrospectivas sobre previsiones paper resueltas; muestras pequeñas no son concluyentes.",
    }


def aggregate_committee_reviews(reviews: list[dict]) -> dict:
    """Aggregate only schema-valid JSON verdicts; free-form model text is never a vote."""
    votes = []
    failures = []
    for review in reviews or []:
        if not isinstance(review, dict):
            failures.append({"reviewer": "unknown", "reason": "invalid_review_record"})
            continue
        role = str(review.get("role") or "unknown")
        if review.get("status") != "complete":
            failures.append({"reviewer": role, "reason": str(review.get("error") or "review_failed")[:120]})
            continue
        verdict, error = parse_committee_report(review.get("report"))
        if error:
            failures.append({"reviewer": role, "reason": error})
            continue
        votes.append({"role": role, "verdict": verdict})
    values = {item["verdict"] for item in votes}
    conflicts = len(values) > 1
    if "reject_for_review" in values:
        consensus = "reject_for_review"
    elif values == {"insufficient_data"}:
        consensus = "insufficient_data"
    elif conflicts:
        consensus = "mixed_review_required"
    elif values == {"review_only"}:
        consensus = "review_only"
    else:
        consensus = "insufficient_data"
    return {
        "consensus": consensus,
        "member_verdicts": votes,
        "contradictions": ([{"type": "committee_verdict_disagreement",
            "severity": "high" if "reject_for_review" in values else "medium",
            "votes": votes,
            "note": "Los revisores discrepan; no se interpreta como aprobación."}] if conflicts else []),
        "completed_reviews": len(votes),
        "received_reviews": sum(1 for item in (reviews or []) if isinstance(item, dict) and item.get("status") == "complete"),
        "committee_size": len(reviews or []),
        "invalid_or_failed_reviews": failures,
        "advisory_only": True,
    }
