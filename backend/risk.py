from dataclasses import dataclass

@dataclass(frozen=True)
class RiskDecision:
    allowed: bool
    quantity: float
    risk_amount: float
    reason: str

def size_position(equity,entry,stop,risk_fraction=0.005,max_exposure=0.25,current_exposure=0.0):
    if min(equity,entry,stop,risk_fraction,max_exposure)<0 or equity==0 or entry==0 or risk_fraction==0 or max_exposure==0:
        return RiskDecision(False,0,0,"Inputs must be positive.")
    if current_exposure<0:return RiskDecision(False,0,0,"Current exposure cannot be negative.")
    distance=abs(entry-stop)
    if distance<=0:return RiskDecision(False,0,0,"Stop distance must be positive.")
    risk_amount=equity*risk_fraction
    remaining_exposure=max(0,equity*max_exposure-current_exposure)
    qty=min(risk_amount/distance,remaining_exposure/entry)
    return RiskDecision(qty>0,qty,qty*distance,"Risk and portfolio exposure limits passed." if qty>0 else "Portfolio exposure limit reached.")
