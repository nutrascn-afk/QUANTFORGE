from backend.agent_telemetry import compact_agent_payload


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
