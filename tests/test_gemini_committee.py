import asyncio
from backend.agents import gemini_committee_review


def test_gemini_committee_uses_three_roles_and_one_synthesis(monkeypatch):
    calls=[]
    async def fake_generate(model,prompt,config,keys):
        calls.append({"model":model,"prompt":prompt,"keys":keys})
        return {"candidates":[{"content":{"parts":[{"text":"{\"verdict\":\"review_only\"}"}]}}]}
    monkeypatch.setattr("backend.agents.generate_content",fake_generate)
    result=asyncio.run(gemini_committee_review([{"symbol":"BTC/USD"}],"paper context","test-model",("k1","k2","k3","k4")))
    assert len(calls)==4
    assert result["reviewer_calls"]==3
    assert result["synthesis_calls"]==1
    assert result["advisory_only"] is True
    assert result["execution_authority"] is False


def test_gemini_committee_fails_if_fewer_than_two_reviewers_work(monkeypatch):
    async def fake_generate(model,prompt,config,keys):
        raise RuntimeError("quota")
    monkeypatch.setattr("backend.agents.generate_content",fake_generate)
    try:
        asyncio.run(gemini_committee_review([{"symbol":"BTC/USD"}],"context","model",("key",)))
    except RuntimeError as exc:
        assert "Fewer than two" in str(exc)
    else:
        raise AssertionError("Expected bounded committee failure")
