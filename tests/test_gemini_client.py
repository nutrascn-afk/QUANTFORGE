import asyncio
import httpx
import pytest
from backend.gemini_client import unique_keys, ordered_keys, generate_content, GeminiPoolError

def test_unique_keys_removes_empty_and_duplicate_values():
    assert unique_keys(("one", "", "one", "two")) == ("one", "two")

def test_round_robin_order_rotates_starting_key():
    assert ordered_keys(("one", "two"), 0) == ("one", "two")
    assert ordered_keys(("one", "two"), 1) == ("two", "one")

def test_quota_error_fails_over_to_second_key(monkeypatch):
    calls=[]
    monkeypatch.setattr("backend.gemini_client._next_key",0)
    class Response:
        def __init__(self,status): self.status_code=status
        def raise_for_status(self):
            if self.status_code >= 400:
                request=httpx.Request("POST","https://example.test")
                raise httpx.HTTPStatusError("error",request=request,response=httpx.Response(self.status_code,request=request))
        def json(self): return {"candidates":[{"content":{"parts":[{"text":"ok"}]}}]}
    class Client:
        def __init__(self,timeout): pass
        async def __aenter__(self): return self
        async def __aexit__(self,*args): pass
        async def post(self,url,headers,json):
            calls.append(headers["x-goog-api-key"])
            return Response(429 if headers["x-goog-api-key"]=="first" else 200)
    monkeypatch.setattr("backend.gemini_client.httpx.AsyncClient",Client)
    result=asyncio.run(generate_content("model","prompt",{},("first","second")))
    assert result["candidates"][0]["content"]["parts"][0]["text"]=="ok"
    assert calls==["first","second"]

def test_bad_request_does_not_retry_other_key(monkeypatch):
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


def test_four_gemini_project_keys_are_deduplicated_and_ordered():
    from backend.config import Settings
    settings=Settings(gemini_api_key="one",gemini_api_key_2="two",
                      gemini_api_key_3="three",gemini_api_key_4="four")
    assert settings.gemini_api_keys==("one","two","three","four")
