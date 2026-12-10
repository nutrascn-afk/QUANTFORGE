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


def test_broker_adapter_status_is_paper_only_and_disconnected(monkeypatch):
    import backend.main as main
    monkeypatch.delenv("ALPACA_PAPER_API_KEY", raising=False)
    monkeypatch.delenv("ALPACA_PAPER_SECRET_KEY", raising=False)
    response=request("GET","/api/brokers")
    assert response.status_code==200
    body=response.json()
    assert body["paper_only"] is True
    assert body["active_adapter"]=="internal_paper"
    assert body["external_execution_enabled"] is False
    alpaca=next(item for item in body["adapters"] if item["adapter"]=="alpaca_paper")
    assert alpaca["configured"] is False
    assert alpaca["connected"] is False
    assert alpaca["enabled_for_execution"] is False
