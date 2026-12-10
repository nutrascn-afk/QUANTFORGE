from .strategies import generate_all_signals

class AgentPipeline:
    """Small deterministic agent pipeline; each stage reports its own outcome."""
    def run(self,frame,symbol):
        stages=[]
        stages.append({"agent":"market_validation","status":"complete","detail":f"{len(frame)} candles received"})
        try:
            signals=generate_all_signals(frame,symbol)
            stages.append({"agent":"strategy_ensemble","status":"complete","detail":f"{len(signals)} candidate signals"})
            selected=max(signals,key=lambda s:s.confidence) if signals else None
            stages.append({"agent":"risk_review","status":"complete","detail":"Sizing and hard limits are applied by the paper broker."})
            return {"symbol":symbol,"signals":[s.__dict__ for s in signals],
                    "selected_signal":selected.__dict__ if selected else None,"pipeline":stages}
        except Exception as exc:
            stages.append({"agent":"strategy_ensemble","status":"error","detail":str(exc)})
            return {"symbol":symbol,"signals":[],"selected_signal":None,"pipeline":stages,"error":str(exc)}
