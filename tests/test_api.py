import asyncio
import httpx
from backend.main import app

def request(method,path):
    async def perform():
        transport=httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport,base_url="http://test") as client:
            return await client.request(method,path)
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
