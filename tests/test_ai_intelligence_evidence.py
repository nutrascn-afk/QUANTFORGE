import json

from backend.ai_intelligence import build_decision_intelligence, evaluate_committee_history, aggregate_committee_reviews


def _forecast(direction, probability_up, timestamp):
    return {
        "status": "complete",
        "model_direction": direction,
        "probability_up": probability_up,
        "probability_down": 1 - probability_up,
        "horizon_bars": 5,
        "calibration_status": "platt_calibrated_chronological_holdout",
        "test_samples": 80,
        "expected_calibration_error": 0.04,
        "drift": {"status": "normal"},
        "forecast_quality": "supported_oos",
        "out_of_sample_accuracy": 0.61,
        "out_of_sample_brier": 0.21,
        "data_as_of": timestamp,
    }


def test_automatic_decision_intelligence_uses_each_symbols_timestamp_matched_forecast():
    timestamp = "2026-12-12T22:00:00+00:00"
    signals = [
        {"symbol": "BTC/USD", "side": "long", "confidence": 0.72, "data_as_of": timestamp},
        {"symbol": "ETH/USD", "side": "short", "confidence": 0.68, "data_as_of": timestamp},
    ]
    context = {
        "candidate_evidence": [
            {"symbol": "BTC/USD", "market": "crypto", "data_as_of": timestamp,
             "specialists": {"predictive_model": _forecast("up", 0.79, timestamp)}},
            {"symbol": "ETH/USD", "market": "crypto", "data_as_of": timestamp,
             "specialists": {"predictive_model": _forecast("down", 0.76, timestamp)}},
        ]
    }

    result = build_decision_intelligence(signals, context)

    assert result["status"] == "complete"
    assert result["forecast_evidence_coverage"] == 1.0
    assert [item["direction"] for item in result["forecasts"]] == ["up", "down"]
    assert [item["forecast_direction"] for item in result["signals"]] == ["up", "down"]
    assert [item["forecast_status"] for item in result["signals"]] == ["complete", "complete"]
    assert result["safety"]["risk_engine_override"] is False


def test_stale_forecast_is_not_attached_to_a_new_signal():
    signals = [{"symbol": "BTC/USD", "side": "short", "confidence": 0.8,
                "data_as_of": "2026-12-12T22:00:00+00:00"}]
    context = {"candidate_evidence": [{
        "symbol": "BTC/USD", "market": "crypto",
        "data_as_of": "2026-12-12T21:00:00+00:00",
        "specialists": {"predictive_model": _forecast(
            "up", 0.85, "2026-12-12T21:00:00+00:00"
        )},
    }]}

    result = build_decision_intelligence(signals, context)

    assert result["status"] == "partial"
    assert result["forecast_evidence_coverage"] == 0.0
    assert result["signals"][0]["forecast_status"] == "unavailable"
    assert result["signals"][0]["forecast_direction"] is None
    assert result["contradictions"] == []


def test_automatic_committee_history_is_included_in_evaluation():
    result = evaluate_committee_history([
        {"kind": "ai_auto_committee_review", "payload": {
            "gemini": {"completed_reviews": 2, "committee_size": 3},
            "committee_consensus": {"provider_count": 2},
        }},
        {"kind": "ai_auto_committee_review_error", "payload": {"error": "timeout"}},
    ])

    assert result["reviews_recorded"] == 1
    assert result["perspective_completion_rate"] == round(2 / 3, 4)
    assert result["failed_review_requests"] == 1


def test_free_form_gemini_text_is_not_counted_as_a_committee_vote():
    result = aggregate_committee_reviews([
        {"role": "quant_strategist", "status": "complete",
         "report": "This looks good. verdict: review_only"},
        {"role": "risk_officer", "status": "complete",
         "report": json.dumps({
             "assessment": "insufficient context",
             "strongest_evidence": "no matching evidence",
             "main_risks": [],
             "missing_information": [],
             "verdict": "insufficient_data",
         })},
    ])

    assert result["completed_reviews"] == 1
    assert result["received_reviews"] == 2
    assert result["consensus"] == "insufficient_data"
    assert len(result["invalid_or_failed_reviews"]) == 1

def test_ai_review_request_accepts_structured_market_evidence():
    from backend.main import DecisionSupportRequest

    evidence = {"candidate_evidence": [{
        "symbol": "BTC/USD",
        "data_as_of": "2026-12-12T22:00:00+00:00",
        "specialists": {"predictive_model": {"status": "complete"}},
    }]}
    request = DecisionSupportRequest(
        signals=[{"symbol": "BTC/USD", "side": "long",
                  "data_as_of": "2026-12-12T22:00:00+00:00"}],
        context=evidence,
    )

    assert request.context == evidence

def test_manual_ai_context_uses_only_fresh_server_owned_evidence(monkeypatch):
    from datetime import datetime, timedelta, timezone
    import backend.main as main

    now = datetime.now(timezone.utc)
    fresh_as_of = "2026-12-12T22:00:00+00:00"
    monkeypatch.setattr(main, "latest_research", {
        "BTC/USD": {
            "symbol": "BTC/USD", "market": "crypto", "timeframe": "1h",
            "ts": now.isoformat(), "data_as_of": fresh_as_of,
            "data_provider": "verified-provider", "data_age_seconds": 10,
            "specialists": {"predictive_model": {"status": "complete", "probability_up": 0.63}},
            "portfolio_budget": {"status": "complete"}, "gate": {"allowed": True},
            "agent_errors": {},
        },
        "ETH/USD": {
            "symbol": "ETH/USD", "market": "crypto", "timeframe": "1h",
            "ts": (now - timedelta(hours=4)).isoformat(), "data_as_of": fresh_as_of,
            "data_provider": "stale-provider", "data_age_seconds": 10,
            "specialists": {"predictive_model": {"status": "complete", "probability_up": 0.99}},
            "portfolio_budget": {"status": "complete"}, "gate": {"allowed": True},
            "agent_errors": {},
        },
    })
    signals = [
        {"symbol": "BTC/USD", "data_as_of": fresh_as_of},
        {"symbol": "ETH/USD", "data_as_of": fresh_as_of},
    ]
    supplied = {"candidate_evidence": [{
        "symbol": "BTC/USD", "data_as_of": fresh_as_of,
        "specialists": {"predictive_model": {"status": "complete", "probability_up": 0.01}},
    }]}

    result = main._verified_ai_context(signals, supplied)

    assert result["evidence_source"] == "server_verified_latest_research"
    assert result["evidence_coverage"] == 0.5
    assert len(result["candidate_evidence"]) == 1
    assert result["candidate_evidence"][0]["specialists"]["predictive_model"]["probability_up"] == 0.63
    assert result["candidate_evidence"][0]["data_provider"] == "verified-provider"
