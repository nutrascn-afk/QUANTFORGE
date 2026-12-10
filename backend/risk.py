from dataclasses import dataclass

@dataclass(frozen=True)
class RiskDecision:
    allowed: bool
    quantity: float
    risk_amount: float
    reason: str

def size_position(equity,entry,stop,risk_fraction=0.005,max_exposure=0.25):
    if min(equity,entry,stop,risk_fraction,max_exposure)<=0:
        return RiskDecision(False,0,0,"Inputs must be positive.")
    distance=abs(entry-stop)
    if distance<=0: return RiskDecision(False,0,0,"Stop distance must be positive.")
    risk_amount=equity*risk_fraction
    qty=min(risk_amount/distance,equity*max_exposure/entry)
    return RiskDecision(qty>0,qty,qty*distance,"Risk and exposure limits passed." if qty>0 else "Zero quantity.")
