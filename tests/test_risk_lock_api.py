import asyncio
from datetime import datetime, timedelta, timezone

import httpx

from backend.main import app


def request(path, acknowledge=None):
    async def perform():
        transport = httpx.ASGITransport(app=app)
        params = {} if acknowledge is None else {"acknowledge": str(acknowledge).lower()}
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            return await client.post(path, params=params)
    return asyncio.run(perform())


def recovered_drawdown_broker():
    from backend.paper import PaperBroker
    broker = PaperBroker(balance=10000, fee_rate=0, spread_bps=0, slippage_bps=0)
    broker.cash = 9000.0
    broker._check_limits()
    broker.day = datetime.now(timezone.utc).date() - timedelta(days=1)
    broker._check_limits()
    assert broker.lock_reason == "Maximum drawdown reached."
    broker.cash = 9300.0
    broker._check_limits()
    assert broker.lock_reason == "Maximum drawdown reached."
    return broker


def test_drawdown_unlock_endpoint_requires_explicit_acknowledgement(monkeypatch):
    import backend.main as main
    broker = recovered_drawdown_broker()
    monkeypatch.setattr(main, "broker", broker)
    response = request("/api/risk/unlock-drawdown")
    assert response.status_code == 400
    assert broker.lock_reason == "Maximum drawdown reached."


def test_drawdown_unlock_rolls_back_when_persistence_fails(monkeypatch):
    import backend.main as main
    broker = recovered_drawdown_broker()
    monkeypatch.setattr(main, "broker", broker)
    monkeypatch.setattr(main.store, "log", lambda *args, **kwargs: None)
    monkeypatch.setattr(main, "persist_broker_state", lambda: False)
    response = request("/api/risk/unlock-drawdown", acknowledge=True)
    assert response.status_code == 503
    assert broker.lock_reason == "Maximum drawdown reached."


def test_drawdown_unlock_succeeds_only_after_persisted_recovery(monkeypatch):
    import backend.main as main
    broker = recovered_drawdown_broker()
    monkeypatch.setattr(main, "broker", broker)
    monkeypatch.setattr(main.store, "log", lambda *args, **kwargs: None)
    monkeypatch.setattr(main, "persist_broker_state", lambda: True)
    response = request("/api/risk/unlock-drawdown", acknowledge=True)
    assert response.status_code == 200
    assert response.json()["released"] is True
    assert broker.lock_reason is None


def test_drawdown_unlock_refuses_to_race_an_active_scan(monkeypatch):
    import backend.main as main
    broker = recovered_drawdown_broker()
    monkeypatch.setattr(main, "broker", broker)
    assert main.scan_lock.acquire(blocking=False)
    try:
        response = request("/api/risk/unlock-drawdown", acknowledge=True)
    finally:
        main.scan_lock.release()
    assert response.status_code == 409
    assert broker.lock_reason == "Maximum drawdown reached."
