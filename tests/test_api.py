import asyncio
import httpx
from backend.main import app

def request(method,path,headers=None):
    async def perform():
        transport=httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport,base_url="http://test") as client:
            return await client.request(method,path,headers=headers)
    return asyncio.run(perform())

def test_health_is_paper_only():
    response=request("GET","/api/health")
    assert response.status_code==200
    assert response.json()["mode"]=="paper-only"
    assert response.json()["live_trading"] is False
    assert isinstance(response.json()["persistence_enabled"], bool)
    assert isinstance(response.json()["persistence_healthy"], bool)
    assert isinstance(response.json()["daily_ai_review_enabled"], bool)
    assert response.json()["scan_health"] in {"waiting", "healthy", "stale", "unknown"}
    assert response.json()["memory_pressure"] in {"normal", "warning", "critical", "unknown"}
    assert isinstance(response.json()["market_data_cache_entries"], int)

def test_dashboard_is_served():
    response=request("GET","/")
    assert response.status_code==200
    assert "QUANTFORGE" in response.text

def test_state_has_risk_fields():
    response=request("GET","/api/state")
    assert response.status_code==200
    body=response.json()
    assert "equity" in body and "drawdown" in body and "open_positions" in body

def test_memory_endpoint_is_available():
    response=request("GET","/api/memory")
    assert response.status_code==200
    assert "patterns" in response.json()

def test_scan_accepts_market_and_symbol_query_parameters(monkeypatch):
    import pandas as pd
    import backend.main as main
    index=pd.date_range(end=pd.Timestamp.now(tz="UTC"),periods=120,freq="h")
    close=pd.Series([100.0]*120,index=index)
    frame=pd.DataFrame({"open":close,"high":close+1,"low":close-1,"close":close,"volume":1000},index=index)
    monkeypatch.setattr(main.market_data,"candles",lambda symbol,market,timeframe,limit:frame)
    response=request("POST","/api/scan?symbols=SPY&symbols=AAPL&market=stock&timeframe=1h")
    assert response.status_code==200
    assert [item["symbol"] for item in response.json()["results"]]==["SPY","AAPL"]
    assert all(item["status"]=="ok" for item in response.json()["results"])

def test_autorun_configuration_endpoint():
    response=request("GET","/api/autorun")
    assert response.status_code==200
    body=response.json()
    assert "enabled" in body and body["interval_seconds"]>=60

def test_remote_api_requires_bearer_token(monkeypatch):
    import backend.main as main
    token="qf-test-token-123456789012345678901234"
    original=main.settings.api_access_token
    object.__setattr__(main.settings,"api_access_token",token)
    try:
        denied=request("GET","/api/state")
        allowed=request("GET","/api/state",headers={"Authorization":"Bearer "+token})
        assert denied.status_code==401
        assert allowed.status_code==200
    finally:
        object.__setattr__(main.settings,"api_access_token",original)


def test_manual_close_uses_fresh_completed_market_bar(monkeypatch):
    import pandas as pd
    import backend.main as main
    from backend.paper import PaperBroker

    broker = PaperBroker(fee_rate=0, spread_bps=0, slippage_bps=0)
    signal = main.Signal("TEST", "long", 100.0, 90.0, 130.0, 0.8, "test", "manual close test")
    assert broker.open(signal)["opened"] is True
    monkeypatch.setattr(main, "broker", broker)

    index = pd.date_range(end=pd.Timestamp.now(tz="UTC"), periods=120, freq="min")
    close = pd.Series([105.0] * 120, index=index)
    frame = pd.DataFrame({
        "open": close, "high": close + 1, "low": close - 1,
        "close": close, "volume": 1000.0,
    }, index=index)
    monkeypatch.setattr(main.market_data, "candles", lambda *args, **kwargs: frame)
    monkeypatch.setattr(main, "market_data_freshness", lambda *args, **kwargs: {"stale": False})
    monkeypatch.setattr(main, "persist_broker_state", lambda: None)
    monkeypatch.setattr(main.store, "log", lambda *args, **kwargs: None)
    monkeypatch.setattr(main, "notify", lambda *args, **kwargs: None)

    response = request("POST", "/api/close-current/TEST")
    assert response.status_code == 200
    assert response.json()["closed"] is True
    assert response.json()["exit"] == 105.0
    assert response.json()["price_source"] == "fresh_1m_close"
    assert "TEST" not in broker.positions


def test_legacy_close_route_ignores_client_supplied_price(monkeypatch):
    import pandas as pd
    import backend.main as main
    from backend.paper import PaperBroker

    broker = PaperBroker(fee_rate=0, spread_bps=0, slippage_bps=0)
    signal = main.Signal("TEST", "long", 100.0, 90.0, 130.0, 0.8, "test", "manual close")
    assert broker.open(signal)["opened"] is True
    monkeypatch.setattr(main, "broker", broker)
    index = pd.date_range(end=pd.Timestamp.now(tz="UTC"), periods=120, freq="min")
    close = pd.Series([105.0] * 120, index=index)
    frame = pd.DataFrame({"open": close, "high": close+1, "low": close-1,
                          "close": close, "volume": 1000.0}, index=index)
    monkeypatch.setattr(main.market_data, "candles", lambda *args, **kwargs: frame)
    monkeypatch.setattr(main, "market_data_freshness", lambda *args, **kwargs: {"stale": False})
    monkeypatch.setattr(main, "persist_broker_state", lambda: None)
    monkeypatch.setattr(main.store, "log", lambda *args, **kwargs: None)
    monkeypatch.setattr(main, "notify", lambda *args, **kwargs: None)

    response = request("POST", "/api/close/TEST?price=1")
    assert response.status_code == 200
    assert response.json()["exit"] == 105.0
    assert response.json()["price_source"] == "fresh_1m_close"


def test_scan_watchdog_flags_missing_first_cycle_after_grace():
    from datetime import timedelta
    import backend.main as main

    previous = main.last_auto_scan_cycle
    try:
        main.last_auto_scan_cycle = None
        status = main.scan_runtime_status(
            now=main.APP_STARTED_AT + timedelta(hours=1)
        )
        assert status["health"] == "stale"
        assert status["age_seconds"] is None
        assert status["uptime_seconds"] > status["stale_after_seconds"]
    finally:
        main.last_auto_scan_cycle = previous


def test_historical_research_dashboard_and_status_are_available():
    page = request("GET", "/historical-research")
    assert page.status_code == 200
    assert "Historical Multi-Market Replay" in page.text

    status = request("GET", "/api/research/historical")
    assert status.status_code == 200
    assert status.json()["status"] in {"idle", "running", "complete", "error"}
