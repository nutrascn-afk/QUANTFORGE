import asyncio
import httpx
import pytest
from backend.gemini_client import unique_keys, ordered_keys, generate_content, GeminiPoolError

def test_unique_keys_removes_empty_and_duplicate_values():
    assert unique_keys(("one", "", "one", "two")) == ("one", "two")

def test_round_robin_order_rotates_starting_key():
    assert ordered_keys(("one", "two"), 0) == ("one", "two")
    assert ordered_keys(("one", "two"), 1) == ("two", "one")

def test_rate_limit_does_not_retry_other_keys(monkeypatch):
    monkeypatch.setattr("backend.gemini_client._quota_manager", None)
    calls=[]
    monkeypatch.setattr("backend.gemini_client._next_key",0)
    class Response:
        status_code=429
        headers={}
        def raise_for_status(self):
            request=httpx.Request("POST","https://example.test")
            raise httpx.HTTPStatusError("rate limited",request=request,response=httpx.Response(429,request=request))
    class Client:
        def __init__(self,timeout): pass
        async def __aenter__(self): return self
        async def __aexit__(self,*args): pass
        async def post(self,url,headers,json):
            calls.append(headers["x-goog-api-key"])
            return Response()
    monkeypatch.setattr("backend.gemini_client.httpx.AsyncClient",Client)
    with pytest.raises(GeminiPoolError,match="project-level cooldown"):
        asyncio.run(generate_content("model","prompt",{},("first","second")))
    assert calls==["first"]
def test_bad_request_does_not_retry_other_key(monkeypatch):
    monkeypatch.setattr("backend.gemini_client._quota_manager", None)
    calls=[]
    monkeypatch.setattr("backend.gemini_client._next_key",0)
    class Response:
        def raise_for_status(self):
            request=httpx.Request("POST","https://example.test")
            raise httpx.HTTPStatusError("bad request",request=request,response=httpx.Response(400,request=request))
    class Client:
        def __init__(self,timeout): pass
        async def __aenter__(self): return self
        async def __aexit__(self,*args): pass
        async def post(self,url,headers,json):
            calls.append(headers["x-goog-api-key"])
            return Response()
    monkeypatch.setattr("backend.gemini_client.httpx.AsyncClient",Client)
    with pytest.raises(GeminiPoolError):
        asyncio.run(generate_content("model","prompt",{},("first","second")))
    assert calls==["first"]

def test_no_keys_fails_clearly():
    with pytest.raises(GeminiPoolError):
        asyncio.run(generate_content("model","prompt",{},()))


def test_empty_gemini_candidate_is_not_counted_as_success(monkeypatch):
    class TrackingQuotaManager:
        def __init__(self):
            self.reserved = 0
            self.records = []

        def reserve(self, *args, **kwargs):
            self.reserved += 1

        def record(self, provider, model, status, usage=None, **kwargs):
            self.reserved -= 1
            self.records.append((status, usage, kwargs))

    class Response:
        status_code = 200
        headers = {}

        def raise_for_status(self):
            return None

        def json(self):
            return {"candidates": [{"content": {"parts": []}}],
                    "usageMetadata": {"totalTokenCount": 20}}

    class Client:
        def __init__(self, timeout):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return None

        async def post(self, *args, **kwargs):
            return Response()

    manager = TrackingQuotaManager()
    monkeypatch.setattr("backend.gemini_client._quota_manager", manager)
    monkeypatch.setattr("backend.gemini_client.httpx.AsyncClient", Client)

    with pytest.raises(GeminiPoolError, match="invalid response"):
        asyncio.run(generate_content("model", "prompt", {"maxOutputTokens": 100}, ("key",)))

    assert manager.reserved == 0
    assert manager.records[0][0] == "error"
