import asyncio
from backend.agents import gemini_committee_review


def test_gemini_committee_runs_three_distinct_bounded_perspectives(monkeypatch):
    calls=[]
    async def fake_generate(model,prompt,config,keys):
        calls.append((prompt,keys,config))
        return {"candidates":[{"content":{"parts":[{"text":"{\"assessment\":\"Revisar\",\"strongest_evidence\":\"Datos paper\",\"main_risks\":[],\"missing_information\":[],\"verdict\":\"review_only\"}"}]}}]}
    monkeypatch.setattr("backend.agents.generate_content",fake_generate)
    result=asyncio.run(gemini_committee_review([{"symbol":"BTC/USD","side":"long"}],
        "paper-only test context","test-model",("k1","k2","k3","k4")))
    assert result["committee_size"]==3
    assert result["completed_reviews"]==3
    assert len(calls)==3
    assert len({review["role"] for review in result["reviews"]})==3
    assert result["advisory_only"] is True
    assert result["consensus"]=="review_only"


def test_gemini_committee_rejects_missing_keys():
    try:
        asyncio.run(gemini_committee_review([{"symbol":"X"}],"","model",()))
    except ValueError:
        return
    raise AssertionError("Expected missing-key validation.")
