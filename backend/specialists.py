"""Deterministic specialist agents for QUANTFORGE. Read-only analytics; no order execution."""
from __future__ import annotations
import math
import re
import pandas as pd

POSITIVE={"beat","growth","surge","bullish","approval","inflow","record","upgrade","strong","rally","optimism","adoption","profit"}
NEGATIVE={"miss","crash","drop","bearish","hack","lawsuit","ban","outflow","downgrade","weak","selloff","inflation","recession","default","war","attack"}
RISK_TERMS={"rate decision","interest rate","federal reserve","fed","cpi","inflation","jobs report","nonfarm","central bank","sec","regulation","lawsuit","hack","exploit","bankruptcy","liquidation","war"}

def _finite(value, default=0.0):
    try:
        v=float(value)
        return v if math.isfinite(v) else default
    except (TypeError,ValueError):
        return default

def market_regime(frame):
    data=frame.iloc[:-1] if frame is not None and len(frame)>1 else frame
    close=pd.to_numeric(data["close"],errors="coerce").dropna()
    if len(close)<55:return {"status":"insufficient_data","regime":"unknown","confidence":0.0,"detail":"At least 55 closes required."}
    fast=close.ewm(span=20,adjust=False).mean()
    slow=close.ewm(span=50,adjust=False).mean()
    atr=(pd.to_numeric(frame["high"])-pd.to_numeric(frame["low"])).rolling(14).mean().iloc[-1]
    gap=(_finite(fast.iloc[-1])- _finite(slow.iloc[-1]))/max(_finite(atr),1e-12)
    slope=(_finite(slow.iloc[-1])-_finite(slow.iloc[-6]))/max(_finite(atr),1e-12)
    if gap>0.35 and slope>0.08: regime="bullish"
    elif gap<-.35 and slope<-.08: regime="bearish"
    else: regime="sideways"
    confidence=min(1.0,abs(gap)/1.5+abs(slope)/3)
    return {"status":"complete","regime":regime,"confidence":round(confidence,3),"ema_gap_atr":round(gap,3),"slow_slope_atr":round(slope,3)}

def anomaly_detection(frame):
    data=frame.iloc[:-1] if frame is not None and len(frame)>1 else frame
    close=pd.to_numeric(data["close"],errors="coerce").dropna()
    volume=pd.to_numeric(data["volume"],errors="coerce").fillna(0)
    if len(close)<30 or len(volume)<30:return {"status":"insufficient_data","anomaly":False,"detail":"At least 30 candles required."}
    returns=close.pct_change().dropna()
    baseline=returns.iloc[:-1].tail(100)
    sigma=float(baseline.std(ddof=1)) if len(baseline)>2 else 0
    delta_return=_finite(returns.iloc[-1])-float(baseline.mean())
    z_return=delta_return/sigma if sigma>1e-12 else (math.copysign(10.0,delta_return) if abs(delta_return)>1e-12 else 0.0)
    vb=volume.iloc[:-1].tail(100);vs=float(vb.std(ddof=1)) if len(vb)>2 else 0
    delta_volume=_finite(volume.iloc[-1])-float(vb.mean())
    z_volume=delta_volume/vs if vs>1e-12 else (math.copysign(10.0,delta_volume) if abs(delta_volume)>1e-12 else 0.0)
    anomalous=abs(z_return)>=3 or z_volume>=3
    return {"status":"complete","anomaly":bool(anomalous),"return_z":round(z_return,2),"volume_z":round(z_volume,2),
            "detail":"Extreme return/volume deviation; verify feed and event context." if anomalous else "No 3-sigma return or volume anomaly."}

def correlation_analysis(frames):
    returns={}
    for symbol,frame in (frames or {}).items():
        data=frame.iloc[:-1] if frame is not None and len(frame)>1 else frame
        close=pd.to_numeric(data["close"],errors="coerce").dropna()
        if len(close)>=4: returns[symbol]=close.pct_change().dropna().tail(100).reset_index(drop=True)
    pairs=[]
    names=list(returns)
    for i,a in enumerate(names):
        for b in names[i+1:]:
            joined=pd.concat([returns[a],returns[b]],axis=1).dropna()
            if len(joined)<20:continue
            value=_finite(joined.iloc[:,0].corr(joined.iloc[:,1]),float("nan"))
            if math.isfinite(value):
                pairs.append({"a":a,"b":b,"correlation":round(value,3),"high_correlation":abs(value)>=.85})
    return {"status":"complete" if pairs else "insufficient_data","pairs":pairs,
            "high_correlation_pairs":[p for p in pairs if p["high_correlation"]],
            "detail":"Pearson correlation of aligned recent candle returns; correlation is not causation."}

def classify_headlines(items):
    scored=[]
    for item in (items or []):
        title=str(item.get("title","")).strip()
        if not title:continue
        words=set(re.findall(r"[a-z]+",title.lower()))
        pos=len(words & POSITIVE);neg=len(words & NEGATIVE)
        score=(pos-neg)/max(1,pos+neg)
        text=title.lower()
        risk=[term for term in RISK_TERMS if term in text]
        scored.append({"title":title,"source":item.get("source",""),"published":item.get("published",""),
                       "sentiment":round(score,2),"risk_terms":risk,"link":item.get("link","")})
    return scored

def news_analysis(items):
    results=classify_headlines(items)
    flagged=[x for x in results if x["risk_terms"]]
    return {"status":"complete" if results else "unavailable","headline_count":len(results),
            "risk_headlines":flagged[:10],"items":results[:15],
            "detail":"Keyword triage only; headlines are not verified event impact or investment advice."}

def sentiment_analysis(items):
    results=classify_headlines(items)
    if not results:return {"status":"unavailable","score":None,"label":"unknown","sample_size":0}
    score=sum(x["sentiment"] for x in results)/len(results)
    label="positive" if score>.15 else "negative" if score<-.15 else "neutral"
    return {"status":"complete","score":round(score,3),"label":label,"sample_size":len(results),
            "detail":"Lexicon-based headline sentiment; small or biased RSS samples are unreliable."}

def position_supervisor(position,frame,selected_signal=None):
    if frame is None or len(frame)<56:
        return {"status":"insufficient_data","action":"hold","reason":"Not enough completed candles to supervise.","automatic_close":False}
    close=pd.to_numeric(frame["close"],errors="coerce").dropna().iloc[:-1]
    if len(close)<55:
        return {"status":"insufficient_data","action":"hold","reason":"Not enough completed candles to supervise.","automatic_close":False}
    fast=close.ewm(span=20,adjust=False).mean()
    slow=close.ewm(span=50,adjust=False).mean()
    side=position.side if hasattr(position,"side") else position.get("side")
    adverse=(side=="long" and bool((fast.iloc[-2:]<slow.iloc[-2:]).all())) or (side=="short" and bool((fast.iloc[-2:]>slow.iloc[-2:]).all()))
    opposite=bool(selected_signal and selected_signal.get("side") and selected_signal["side"]!=side)
    # Early exit requires two independent confirmations to reduce whipsaw closes.
    should_close=bool(adverse and opposite)
    reasons=[]
    if adverse:reasons.append("EMA20/EMA50 alignment adverse on two completed candles")
    if opposite:reasons.append("Opposite strategy signal detected")
    return {"status":"complete","action":"close" if should_close else "review_exit" if adverse or opposite else "hold",
            "reason":"; ".join(reasons) if reasons else "No early-exit condition detected.",
            "automatic_close":should_close,
            "note":"Paper-only early exit requires both persistent adverse EMA alignment and an opposing strategy signal; stop-loss and take-profit remain active."}
