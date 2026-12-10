import json
import httpx
import pytest

from backend.broker_adapters import AlpacaPaperAdapter


def make_adapter(handler):
    client = httpx.Client(transport=httpx.MockTransport(handler))
    return AlpacaPaperAdapter("paper-key", "paper-secret", client)


def test_adapter_is_paper_only_and_never_reports_secret_values():
    adapter = AlpacaPaperAdapter("secret-id", "secret-value")
    status = adapter.status()
    assert status["endpoint"] == "paper-api.alpaca.markets"
    assert status["configured"] is True
    assert status["connected"] is False
    assert status["enabled_for_execution"] is False
    assert "secret-value" not in json.dumps(status)
    assert "secret-id" not in json.dumps(status)


def test_adapter_refuses_requests_without_credentials():
    adapter = AlpacaPaperAdapter()
    with pytest.raises(RuntimeError, match="credentials"):
        adapter.account()


def test_submit_order_uses_paper_host_and_idempotency_lookup():
    calls = []

    def handler(request):
        calls.append(request)
        if request.url.path.endswith("orders:by_client_order_id"):
            return httpx.Response(404, json={"message": "not found"})
        return httpx.Response(200, json={"id": "order-1", "status": "accepted"})

    result = make_adapter(handler).submit_order(
        "AAPL", 2, "buy", "limit", "day", 190.5, "qf-test-001")
    assert result["id"] == "order-1"
    assert len(calls) == 2
    assert all(request.url.host == "paper-api.alpaca.markets" for request in calls)
    assert calls[0].method == "GET"
    assert calls[1].method == "POST"
    payload = json.loads(calls[1].content)
    assert payload["client_order_id"] == "qf-test-001"
    assert payload["limit_price"] == "190.5"


def test_submit_order_returns_existing_order_without_duplicate_post():
    calls = []

    def handler(request):
        calls.append(request)
        return httpx.Response(200, json={"id": "already-submitted"})

    result = make_adapter(handler).submit_order("AAPL", 1, "buy", client_order_id="same-key")
    assert result["id"] == "already-submitted"
    assert len(calls) == 1
    assert calls[0].method == "GET"


@pytest.mark.parametrize("kwargs", [
    {"quantity": 0}, {"quantity": -1}, {"quantity": float("nan")},
    {"side": "hold"}, {"order_type": "iceberg"}, {"client_order_id": ""},
])
def test_submit_order_rejects_unsafe_inputs(kwargs):
    defaults = {"symbol": "AAPL", "quantity": 1, "side": "buy", "client_order_id": "id-1"}
    defaults.update(kwargs)
    adapter = AlpacaPaperAdapter("key", "secret")
    with pytest.raises(ValueError):
        adapter.submit_order(**defaults)


def test_limit_order_requires_a_valid_price():
    adapter = AlpacaPaperAdapter("key", "secret")
    with pytest.raises(ValueError, match="limit_price"):
        adapter.submit_order("AAPL", 1, "buy", order_type="limit", client_order_id="id-1")
