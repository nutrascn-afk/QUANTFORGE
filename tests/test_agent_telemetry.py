from backend.agent_telemetry import (
    agent_health_status,
    build_agent_record,
    compact_agent_payload,
)


def test_compact_agent_payload_bounds_strings_lists_and_nested_objects():
    payload = {
        "detail": "x" * 500,
        "items": [{"value": i} for i in range(10)],
        "nested": {"a": {"b": {"c": {"d": "deep"}}}},
    }
    compact = compact_agent_payload(payload)
    assert len(compact["detail"]) == 320
    assert len(compact["items"]) == 5
    assert compact["nested"]["a"]["b"]["c"] == "{'d': 'deep'}"


def test_agent_health_distinguishes_success_idle_and_failure():
    assert agent_health_status("complete") == "active"
    assert agent_health_status("insufficient_data") == "idle"
    assert agent_health_status("configured_on_demand") == "idle"
    assert agent_health_status("error") == "degraded"
    assert agent_health_status("partial") == "degraded"
    assert agent_health_status("blocked") == "degraded"


def test_agent_record_is_bounded_and_keeps_run_metadata():
    record = build_agent_record(
        "error",
        detail="failure " * 100,
        input_data={"symbol": "BTC/USD", "payload": "x" * 500},
        output={"items": list(range(20))},
        error="provider failed " * 50,
        run_ts="2026-12-12T12:00:00+00:00",
        duration_ms=12.8,
    )
    assert record["health"] == "degraded"
    assert record["ts"] == "2026-12-12T12:00:00+00:00"
    assert len(record["detail"]) == 320
    assert len(record["error"]) == 320
    assert len(record["input"]["payload"]) == 320
    assert len(record["output"]["items"]) == 5
    assert record["duration_ms"] == 13


def test_unknown_agent_status_is_not_reported_as_healthy():
    assert agent_health_status("unexpected_provider_state") == "degraded"



def test_limited_evidence_is_never_reported_as_fully_healthy():
    for status in (
        "proxy_only",
        "estimated",
        "indicative_only",
        "small_sample",
        "historical_conditional_statistics",
        "throttled",
        "partial",
        "invalid_data",
        "stale_data",
        "blocked",
    ):
        assert agent_health_status(status) == "degraded", status


def test_missing_inputs_are_idle_not_successful():
    for status in (
        "unavailable",
        "insufficient_data",
        "insufficient_sample",
        "insufficient_calibration_sample",
        "configured_on_demand",
        "not_configured",
        "pending",
    ):
        assert agent_health_status(status) == "idle", status
