import os
import httpx

async def advise(signal:dict,context:str=""):
    """Optional Ollama explanation. Deterministic local fallback works without an API key."""
    local={"provider":"local","summary":f"{signal.get('strategy')} generated a {signal.get('side')} setup for {signal.get('symbol')}.",
           "caution":"Signal is rule-based, not a forecast. Check spread, liquidity, news and risk before paper execution."}
    base=os.getenv("OLLAMA_URL","").rstrip("/")
    if not base:return local
    try:
        async with httpx.AsyncClient(timeout=12) as client:
            response=await client.post(base+"/api/generate",json={"model":os.getenv("OLLAMA_MODEL","qwen2.5:3b"),
                "prompt":"Explain this paper-trading signal cautiously. Do not predict returns. "+str(signal)+" "+context,"stream":False})
            response.raise_for_status();body=response.json()
            return {"provider":"ollama","summary":body.get("response","").strip(),"caution":local["caution"]}
    except Exception as exc:
        return {**local,"fallback_reason":str(exc)}
