from dataclasses import dataclass
import os
from dotenv import load_dotenv

load_dotenv()

@dataclass(frozen=True)
class Settings:
    paper_mode: bool = os.getenv("PAPER_MODE","true").lower()=="true"
    live_trading_enabled: bool = os.getenv("LIVE_TRADING_ENABLED","false").lower()=="true"
    initial_balance: float = float(os.getenv("INITIAL_BALANCE","10000"))
    risk_per_trade: float = float(os.getenv("RISK_PER_TRADE","0.005"))
    max_exposure: float = float(os.getenv("MAX_EXPOSURE","0.25"))
    max_daily_loss: float = float(os.getenv("MAX_DAILY_LOSS","0.03"))
    max_drawdown: float = float(os.getenv("MAX_DRAWDOWN","0.10"))
    fee_rate: float = float(os.getenv("FEE_RATE","0.001"))
    spread_bps: float = float(os.getenv("SPREAD_BPS","2"))
    slippage_bps: float = float(os.getenv("SLIPPAGE_BPS","3"))
    database_path: str = os.getenv("DATABASE_PATH","quantforge.db")

    def validate(self):
        if not self.paper_mode or self.live_trading_enabled:
            raise RuntimeError("Paper-only: PAPER_MODE=true and LIVE_TRADING_ENABLED=false are mandatory.")
        if self.initial_balance <= 0:
            raise ValueError("INITIAL_BALANCE must be positive.")
        for key in ("risk_per_trade","max_exposure","max_daily_loss","max_drawdown"):
            if not 0 < getattr(self,key) < 1:
                raise ValueError(f"{key} must be between 0 and 1.")
        if min(self.fee_rate,self.spread_bps,self.slippage_bps) < 0:
            raise ValueError("Trading costs cannot be negative.")

settings=Settings()
