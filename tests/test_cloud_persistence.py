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


@pytest.mark.parametrize(
    ("configured_url", "expected_url"),
    [
        ("https://example.supabase.co", "https://example.supabase.co"),
        ("https://example.supabase.co/", "https://example.supabase.co"),
        ("https://example.supabase.co/rest/v1", "https://example.supabase.co"),
        ("https://example.supabase.co/rest/v1/", "https://example.supabase.co"),
        (
            "https://example.supabase.co/rest/v1/rest/v1",
            "https://example.supabase.co",
        ),
    ],
)
def test_supabase_project_url_is_normalized(configured_url, expected_url):
    from backend.cloud_store import SupabasePersistence

    cloud = SupabasePersistence(configured_url, "secret")
    assert cloud.url == expected_url


def test_supabase_request_appends_exactly_one_rest_prefix():
    import httpx
    from backend.cloud_store import SupabasePersistence

    class RecordingClient:
        requested_url = None

        def request(self, method, url, **kwargs):
            self.requested_url = url
            return httpx.Response(200, json=[], request=httpx.Request(method, url))

    cloud = SupabasePersistence("https://example.supabase.co/rest/v1/", "secret")
    fake = RecordingClient()
    cloud.client = fake
    cloud.load_state()

    assert fake.requested_url == (
        "https://example.supabase.co/rest/v1/quantforge_state"
    )
