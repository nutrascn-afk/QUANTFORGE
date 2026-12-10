import pytest
from backend.paper import PaperBroker

def test_paper_broker_state_round_trip():
    original = PaperBroker(10000)
    snapshot = original.export_state()
    restored = PaperBroker(10000)
    restored.restore_state(snapshot)
    assert restored.cash == original.cash
    assert restored.initial_balance == original.initial_balance
    assert restored.positions == {}
    assert restored.trades == []

def test_restore_rejects_unknown_snapshot_version():
    with pytest.raises(ValueError):
        PaperBroker().restore_state({"version": 99})


def test_supabase_event_error_is_not_cleared_by_successful_state_save():
    import httpx
    from backend.cloud_store import SupabasePersistence

    class FakeClient:
        fail_events = True
        def request(self, method, url, **kwargs):
            request = httpx.Request(method, url)
            if "quantforge_events" in url and self.fail_events:
                response = httpx.Response(503, request=request)
            else:
                response = httpx.Response(201, json=[], request=request)
            return response

    cloud = SupabasePersistence("https://example.supabase.co", "secret")
    cloud.client = FakeClient()
    with pytest.raises(httpx.HTTPStatusError):
        cloud.append_event("trade", {}, "2026-01-01T00:00:00Z", "event-key")
    assert cloud.status()["last_event_error"]
    cloud.save_state({"version": 1})
    assert cloud.status()["last_error"] == cloud.status()["last_event_error"]
    cloud.client.fail_events = False
    cloud.append_event("trade", {}, "2026-01-01T00:00:00Z", "event-key")
    assert cloud.status()["last_error"] is None
