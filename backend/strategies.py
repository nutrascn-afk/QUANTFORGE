import pandas as pd
from .indicators import validate_ohlcv,ema,rsi,atr
from .strategy import Signal

def trend_signal(frame,symbol):
    data=validate_ohlcv(frame).iloc[:-1]
    if len(data)<60:return None
    fast,slow=ema(data.close,20),ema(data.close,50);mom,vol=rsi(data.close),atr(data)
    if pd.isna(fast.iloc[-2]) or pd.isna(vol.iloc[-1]):return None
    up=fast.iloc[-2]<=slow.iloc[-2] and fast.iloc[-1]>slow.iloc[-1]
    down=fast.iloc[-2]>=slow.iloc[-2] and fast.iloc[-1]<slow.iloc[-1]
    if up and 45<=mom.iloc[-1]<=72:side,reason="long","EMA 20/50 bullish crossover with RSI confirmation."
    elif down and 28<=mom.iloc[-1]<=55:side,reason="short","EMA 20/50 bearish crossover with RSI confirmation."
    else:return None
    px=float(data.close.iloc[-1]);d=2*float(vol.iloc[-1])
    return Signal(symbol,side,px,px-d if side=="long" else px+d,px+3*d if side=="long" else px-3*d,.65,"TREND_EMA_RSI",reason)

def breakout_signal(frame,symbol):
    data=validate_ohlcv(frame).iloc[:-1]
    if len(data)<30:return None
    prior=data.iloc[-21:-1];last=data.iloc[-1];vol=float(atr(data).iloc[-1])
    if vol<=0:return None
    upper=float(prior.high.max());lower=float(prior.low.min());px=float(last.close)
    avg=float(data.volume.iloc[-21:-1].mean());volume_ok=avg<=0 or float(last.volume)>=1.1*avg
    if px>upper and volume_ok:side,reason="long","20-candle high breakout with volume confirmation."
    elif px<lower and volume_ok:side,reason="short","20-candle low breakdown with volume confirmation."
    else:return None
    d=2*vol
    return Signal(symbol,side,px,px-d if side=="long" else px+d,px+3*d if side=="long" else px-3*d,.7,"DONCHIAN_BREAKOUT",reason)

def mean_reversion_signal(frame,symbol):
    data=validate_ohlcv(frame).iloc[:-1]
    if len(data)<30:return None
    mid=data.close.rolling(20).mean();std=data.close.rolling(20).std()
    lower,upper=mid-2*std,mid+2*std;mom=rsi(data.close);vol=float(atr(data).iloc[-1])
    px=float(data.close.iloc[-1]);center=float(mid.iloc[-1])
    if vol<=0 or pd.isna(lower.iloc[-1]):return None
    if px<lower.iloc[-1] and mom.iloc[-1]<30 and center>px:side,stop,target="long",px-1.5*vol,center
    elif px>upper.iloc[-1] and mom.iloc[-1]>70 and center<px:side,stop,target="short",px+1.5*vol,center
    else:return None
    return Signal(symbol,side,px,stop,target,.6,"MEAN_REVERSION_BB_RSI","Bollinger extension with RSI extreme; target is the middle band.")

def momentum_signal(frame,symbol,lookback=20,threshold=0.025):
    """Cost-aware paper candidate for persistent directional momentum."""
    data=validate_ohlcv(frame).iloc[:-1]
    if len(data)<max(60,lookback+2):return None
    fast,slow=ema(data.close,20),ema(data.close,50)
    mom=rsi(data.close);vol=atr(data)
    px=float(data.close.iloc[-1]);reference=float(data.close.iloc[-lookback-1])
    if reference<=0 or pd.isna(fast.iloc[-1]) or pd.isna(slow.iloc[-1]) or pd.isna(mom.iloc[-1]):
        return None
    change=px/reference-1
    distance=float(vol.iloc[-1])
    if distance<=0:return None
    if px>float(fast.iloc[-1])>float(slow.iloc[-1]) and change>=threshold and mom.iloc[-1]>=50:
        side="long"
    elif px<float(fast.iloc[-1])<float(slow.iloc[-1]) and change<=-threshold and mom.iloc[-1]<=50:
        side="short"
    else:
        return None
    stop_distance=2*distance
    return Signal(symbol,side,px,
        px-stop_distance if side=="long" else px+stop_distance,
        px+3*stop_distance if side=="long" else px-3*stop_distance,
        .62,"MOMENTUM_ROC_EMA",
        f"{lookback}-bar momentum {change:.2%} with EMA20/50 alignment and RSI confirmation.")


def generate_all_signals(frame,symbol):
    signals=[trend_signal(frame,symbol),breakout_signal(frame,symbol),mean_reversion_signal(frame,symbol),momentum_signal(frame,symbol)]
    return [s for s in signals if s is not None]


def _strategy_family(signal):
    name=str(getattr(signal,"strategy","")).upper()
    if "MEAN_REVERSION" in name:
        return "mean_reversion"
    if "BREAKOUT" in name or "DONCHIAN" in name:
        return "breakout"
    if "MOMENTUM" in name or "ROC" in name:
        return "momentum"
    if "TREND" in name or "EMA" in name:
        return "trend"
    return "other"


def rank_strategy_candidates(signals, regime="unknown", volatility_regime="stable",
                             regime_confidence=0.0):
    """Rank valid single-instrument signals using regime fit and risk geometry.

    This router ranks candidates; it never creates signals, changes risk limits,
    or promotes research-only pairs/grid strategies into the execution path.
    """
    regime=str(regime or "unknown").lower()
    volatility_regime=str(volatility_regime or "unknown").lower()
    confidence=max(0.0,min(1.0,float(regime_confidence or 0.0)))
    if regime not in {"bullish","bearish","sideways"} or confidence<0.20:
        regime="unknown"
        confidence=0.0

    rows=[]
    for signal in signals or []:
        try:
            side=str(signal.side).lower()
            price=float(signal.price);stop=float(signal.stop);target=float(signal.target)
            raw_confidence=max(0.0,min(1.0,float(signal.confidence)))
            if side not in {"long","short"} or not all(pd.notna(x) for x in (price,stop,target,raw_confidence)):
                continue
            if price<=0 or raw_confidence<=0:
                continue
            risk=(price-stop) if side=="long" else (stop-price)
            reward=(target-price) if side=="long" else (price-target)
            if risk<=0 or reward<=0:
                continue
            rr=reward/risk
            if rr<1.0:
                continue
            family=_strategy_family(signal)
            regime_factor=1.0
            rationale=[]
            directional=family in {"trend","momentum","breakout"}
            if regime=="sideways":
                if family=="mean_reversion":
                    regime_factor+=0.25*confidence
                    rationale.append("mean reversion favored in sideways regime")
                elif directional:
                    regime_factor-=0.20*confidence
                    rationale.append("directional strategy discounted in sideways regime")
            elif regime in {"bullish","bearish"}:
                aligned=(side=="long" if regime=="bullish" else side=="short")
                if directional and aligned:
                    regime_factor+=0.20*confidence
                    rationale.append(f"{regime}-aligned directional strategy")
                elif directional and not aligned:
                    regime_factor-=0.45*confidence
                    rationale.append("direction conflicts with detected trend")
                elif family=="mean_reversion":
                    regime_factor-=0.12*confidence
                    rationale.append("counter-trend mean reversion discounted")
            volatility_factor=1.0
            if volatility_regime=="expanding":
                if family=="breakout":
                    volatility_factor+=0.20
                    rationale.append("breakout favored during volatility expansion")
                elif family=="momentum":
                    volatility_factor+=0.08
                    rationale.append("momentum modestly favored during volatility expansion")
                elif family=="mean_reversion":
                    volatility_factor-=0.20
                    rationale.append("mean reversion discounted during volatility expansion")
            elif volatility_regime=="contracting":
                if family=="mean_reversion":
                    volatility_factor+=0.12
                    rationale.append("mean reversion favored during volatility contraction")
                elif family=="breakout":
                    volatility_factor-=0.08
                    rationale.append("breakout discounted during volatility contraction")
            rr_factor=min(1.15,max(0.80,rr/2.0))
            score=raw_confidence*max(0.05,regime_factor)*max(0.05,volatility_factor)*rr_factor
            rows.append({"signal":signal,"score":score,"confidence":raw_confidence,
                         "risk_reward":rr,"family":family,"rationale":rationale})
        except (AttributeError,TypeError,ValueError,OverflowError):
            continue

    rows.sort(key=lambda row:(row["score"],row["confidence"],row["risk_reward"],
                              str(getattr(row["signal"],"strategy",""))),reverse=True)
    report={
        "status":"complete" if rows else "no_valid_candidates",
        "regime":regime,"regime_confidence":round(confidence,3),
        "volatility_regime":volatility_regime,
        "candidate_count":len(signals or []),"valid_candidate_count":len(rows),
        "ranked_candidates":[{
            "symbol":getattr(row["signal"],"symbol",""),
            "strategy":getattr(row["signal"],"strategy",""),
            "family":row["family"],"side":row["signal"].side,
            "raw_confidence":round(row["confidence"],4),
            "router_score":round(row["score"],4),
            "risk_reward_ratio":round(row["risk_reward"],3),
            "rationale":row["rationale"] or ["neutral regime weighting; ranked by confidence and risk/reward"],
            "selected":index==0,
        } for index,row in enumerate(rows)],
        "selection_policy":"Regime fit + volatility fit + confidence + reward/risk; invalid geometry and reward/risk below 1.0 are rejected.",
        "execution_scope":"Single-instrument paper signals only. Pairs, statistical-arbitrage and grid remain research-only.",
    }
    return [row["signal"] for row in rows],report


def route_signals(signals, regime="unknown", volatility_regime="stable",
                  regime_confidence=0.0):
    """Compatibility filter for regime eligibility, followed by deterministic ranking."""
    if not signals:
        return []
    regime=str(regime or "unknown").lower()
    if regime=="sideways":
        preferred=[s for s in signals if _strategy_family(s)=="mean_reversion"]
    elif regime=="bullish":
        preferred=[s for s in signals if s.side=="long" and
                   _strategy_family(s) in {"trend","breakout","momentum"}]
    elif regime=="bearish":
        preferred=[s for s in signals if s.side=="short" and
                   _strategy_family(s) in {"trend","breakout","momentum"}]
    else:
        preferred=list(signals)
    if volatility_regime=="expanding":
        breakout=[s for s in preferred if _strategy_family(s)=="breakout"]
        if breakout:
            preferred=breakout
    return rank_strategy_candidates(preferred,regime,volatility_regime,regime_confidence)[0]
