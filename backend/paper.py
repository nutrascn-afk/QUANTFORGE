from dataclasses import dataclass,asdict
from datetime import datetime,timezone,date
from .risk import size_position

@dataclass
class Position:
    symbol:str; side:str; quantity:float; entry:float; stop:float; target:float
    margin:float; entry_fee:float; opened_at:str; strategy:str

class PaperBroker:
    def __init__(self,balance=10000,fee_rate=.001,spread_bps=2,slippage_bps=3,
                 risk_fraction=.005,max_exposure=.25,max_daily_loss=.03,max_drawdown=.10):
        self.initial_balance=float(balance); self.cash=float(balance); self.fee=fee_rate
        self.cost=(spread_bps+slippage_bps)/10000; self.risk_fraction=risk_fraction
        self.max_exposure=max_exposure; self.max_daily_loss=max_daily_loss; self.max_drawdown=max_drawdown
        self.positions={}; self.trades=[]; self.marks={}; self.peak_equity=float(balance); self.day=datetime.now(timezone.utc).date()
        self.day_start_equity=float(balance); self.paused=False; self.lock_reason=None
    def export_state(self):
        return {"version":1,"initial_balance":self.initial_balance,"cash":self.cash,"positions":[asdict(p) for p in self.positions.values()],
                "trades":self.trades,"marks":self.marks,"peak_equity":self.peak_equity,"day":self.day.isoformat(),
                "day_start_equity":self.day_start_equity,"paused":self.paused,"lock_reason":self.lock_reason}

    def restore_state(self,state):
        if not isinstance(state,dict) or state.get("version")!=1: raise ValueError("Unsupported paper broker snapshot.")
        positions={}
        for raw in state.get("positions",[]):
            position=Position(**raw)
            if position.side not in ("long","short") or position.quantity<=0 or position.entry<=0:
                raise ValueError("Invalid persisted paper position.")
            positions[position.symbol]=position
        cash=float(state["cash"]); initial=float(state["initial_balance"])
        if cash<0 or initial<=0: raise ValueError("Invalid persisted paper balance.")
        self.cash=cash; self.initial_balance=initial; self.positions=positions
        self.trades=list(state.get("trades",[])); self.marks={str(k):float(v) for k,v in state.get("marks",{}).items()}
        self.peak_equity=float(state.get("peak_equity",initial)); self.day=date.fromisoformat(state.get("day",datetime.now(timezone.utc).date().isoformat()))
        self.day_start_equity=float(state.get("day_start_equity",initial)); self.paused=bool(state.get("paused",False))
        self.lock_reason=state.get("lock_reason")

    def _equity(self,marks=None):
        marks=self.marks if marks is None else marks
        total=self.cash
        for p in self.positions.values():
            px=marks.get(p.symbol,p.entry)
            direction=1 if p.side=="long" else -1
            exit_px=px*(1-self.cost if p.side=="long" else 1+self.cost)
            gross=(exit_px-p.entry)*p.quantity*direction
            exit_fee=abs(exit_px*p.quantity)*self.fee
            total+=p.margin+gross-exit_fee
        return total
    def valuation(self):
        """Return a position-level valuation using the broker's canonical marks.

        This deliberately does not fetch market data: valuation, /api/state and
        Telegram status must describe one consistent accounting snapshot.
        """
        self._check_limits()
        equity=self._equity()
        positions=[]
        for p in self.positions.values():
            mark=float(self.marks.get(p.symbol,p.entry))
            direction=1 if p.side=="long" else -1
            exit_px=mark*(1-self.cost if p.side=="long" else 1+self.cost)
            gross=(exit_px-p.entry)*p.quantity*direction
            exit_fee=abs(exit_px*p.quantity)*self.fee
            # Entry fees were already deducted from cash at fill time.
            # Subtracting them here would double-count them in open P/L.
            net=gross-exit_fee
            positions.append({
                "symbol":p.symbol,"side":p.side,"quantity":p.quantity,
                "entry":p.entry,"mark_price":mark,
                "unrealized_pnl":round(net,2),
                "margin":round(p.margin,2),
                "mark_source":"paper_broker_last_mark",
            })
        total_pnl=equity-self.initial_balance
        return {
            "cash":round(self.cash,2),"equity":round(equity,2),
            "initial_balance":self.initial_balance,
            "total_pnl":round(total_pnl,2),
            "total_return_pct":round(total_pnl/max(self.initial_balance,1)*100,4),
            "unrealized_pnl":round(sum(p["unrealized_pnl"] for p in positions),2),
            "open_positions":positions,
            "paused":self.paused,"lock_reason":self.lock_reason,
            "drawdown":round(max(0,(self.peak_equity-equity)/max(self.peak_equity,1)),4),
            "as_of":datetime.now(timezone.utc).isoformat(),
        }

    def state(self,marks=None):
        self._check_limits(); equity=self._equity(marks); self.peak_equity=max(self.peak_equity,equity)
        return {"cash":round(self.cash,2),"equity":round(equity,2),"initial_balance":self.initial_balance,
                "realized_trades":len(self.trades),"open_positions":[asdict(p) for p in self.positions.values()],
                "paused":self.paused,"lock_reason":self.lock_reason,
                "drawdown":round(max(0,(self.peak_equity-equity)/max(self.peak_equity,1)),4)}
    def open(self,signal,risk_scale=1.0):
        self._check_limits()
        try:risk_scale=float(risk_scale)
        except (TypeError,ValueError):risk_scale=0.0
        risk_scale=max(0.0,min(1.0,risk_scale))
        if risk_scale<=0:return {"opened":False,"reason":"Dynamic risk governor blocked this entry."}
        if self.paused or self.lock_reason:return {"opened":False,"reason":self.lock_reason or "Trading paused."}
        if signal.symbol in self.positions:return {"opened":False,"reason":"Position already open for this symbol."}
        px=signal.price*(1+self.cost if signal.side=="long" else 1-self.cost)
        current_exposure=sum(abs(self.marks.get(p.symbol,p.entry)*p.quantity) for p in self.positions.values())
        decision=size_position(self._equity(),px,signal.stop,self.risk_fraction*risk_scale,self.max_exposure,current_exposure)
        if not decision.allowed:return {"opened":False,"reason":decision.reason}
        margin=decision.quantity*px; fee=margin*self.fee
        if margin+fee>self.cash:return {"opened":False,"reason":"Insufficient cash for 1x simulated margin."}
        self.cash-=margin+fee
        self.positions[signal.symbol]=Position(signal.symbol,signal.side,decision.quantity,px,signal.stop,signal.target,
            margin,fee,datetime.now(timezone.utc).isoformat(),signal.strategy)
        self.marks[signal.symbol]=px
        return {"opened":True,"quantity":decision.quantity,"execution_price":px,"risk":decision.risk_amount,
                "risk_scale":risk_scale}
    def tighten_stop(self,symbol,candidate_stop,price):
        p=self.positions.get(symbol)
        if not p:return {"updated":False,"reason":"No open position."}
        candidate=float(candidate_stop);price=float(price)
        if p.side=="long" and p.stop<candidate<price:
            p.stop=candidate
            return {"updated":True,"stop":p.stop}
        if p.side=="short" and price<candidate<p.stop:
            p.stop=candidate
            return {"updated":True,"stop":p.stop}
        return {"updated":False,"stop":p.stop,"reason":"Trailing stop cannot loosen or cross the current mark."}
    def mark(self,symbol,price):
        p=self.positions.get(symbol)
        if not p:return None
        self.marks[symbol]=price
        stop=price<=p.stop if p.side=="long" else price>=p.stop
        target=price>=p.target if p.side=="long" else price<=p.target
        if stop or target:return self.close(symbol,price,"stop" if stop else "target")
        self._check_limits()
        return None
    def close(self,symbol,price,reason="manual"):
        p=self.positions.pop(symbol,None)
        self.marks.pop(symbol,None)
        if not p:return {"closed":False,"reason":"No open position."}
        exit_px=price*(1-self.cost if p.side=="long" else 1+self.cost)
        gross=(exit_px-p.entry)*p.quantity*(1 if p.side=="long" else -1)
        exit_fee=abs(exit_px*p.quantity)*self.fee; pnl=gross-p.entry_fee-exit_fee
        self.cash+=p.margin+gross-exit_fee
        trade={"symbol":symbol,"side":p.side,"strategy":p.strategy,"quantity":p.quantity,"entry":p.entry,"exit":exit_px,
               "gross_pnl":gross,"fees":p.entry_fee+exit_fee,"pnl":pnl,"reason":reason,
               "closed_at":datetime.now(timezone.utc).isoformat()}
        self.trades.append(trade); self._check_limits()
        return {"closed":True,**trade}
    def _check_limits(self):
        today=datetime.now(timezone.utc).date(); equity=self._equity()
        if today!=self.day:
            self.day,self.day_start_equity=today,equity
            if self.lock_reason=="Daily loss limit reached.":
                self.lock_reason=None
        self.peak_equity=max(self.peak_equity,equity)
        daily=(self.day_start_equity-equity)/max(self.day_start_equity,1)
        dd=(self.peak_equity-equity)/max(self.peak_equity,1)
        if daily>=self.max_daily_loss:self.lock_reason="Daily loss limit reached."
        elif dd>=self.max_drawdown:self.lock_reason="Maximum drawdown reached."
