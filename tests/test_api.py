from fastapi.testclient import TestClient
from backend.main import app

client=TestClient(app)

def test_health_is_paper_only():
 response=client.get("/api/health")
 assert response.status_code==200
 assert response.json()["mode"]=="paper-only"
 assert response.json()["live_trading"] is False

def test_dashboard_is_served():
 response=client.get("/")
 assert response.status_code==200
 assert "QUANTFORGE" in response.text

def test_state_has_risk_fields():
 response=client.get("/api/state")
 assert response.status_code==200
 body=response.json()
 assert "equity" in body and "drawdown" in body and "open_positions" in body

def test_memory_endpoint_is_available():
 response=client.get("/api/memory")
 assert response.status_code==200
 assert "patterns" in response.json()
