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
    bot_autorun: bool = os.getenv("BOT_AUTORUN","false").lower()=="true"
    scan_interval_seconds: int = int(os.getenv("SCAN_INTERVAL_SECONDS","900"))
    scan_symbols: tuple = tuple(s.strip() for s in os.getenv("SCAN_SYMBOLS","BTC/USD,ETH/USD,SOL/USD").split(",") if s.strip())
    scan_market: str = os.getenv("SCAN_MARKET","crypto")
    scan_timeframe: str = os.getenv("SCAN_TIMEFRAME","1h")
    cors_origins: tuple = tuple(s.strip() for s in os.getenv("CORS_ORIGINS","https://nutrascn-afk.github.io,http://localhost:8000,http://127.0.0.1:8000").split(",") if s.strip())
    api_access_token: str = os.getenv("API_ACCESS_TOKEN","")
    supabase_url: str = os.getenv("SUPABASE_URL","")
    supabase_secret_key: str = os.getenv("SUPABASE_SECRET_KEY",os.getenv("SUPABASE_SERVICE_ROLE_KEY",""))
    gemini_api_key: str = os.getenv("GEMINI_API_KEY","")
    gemini_api_key_2: str = os.getenv("GEMINI_API_KEY_2","")
    gemini_api_key_3: str = os.getenv("GEMINI_API_KEY_3","")
    gemini_api_key_4: str = os.getenv("GEMINI_API_KEY_4","")
    gemini_model: str = os.getenv("GEMINI_MODEL","gemini-3.1-flash-lite")
    groq_api_key: str = os.getenv("GROQ_API_KEY","")
    groq_model: str = os.getenv("GROQ_MODEL","openai/gpt-oss-120b")
    openrouter_api_key: str = os.getenv("OPENROUTER_API_KEY","")
    openrouter_model: str = os.getenv("OPENROUTER_MODEL","openrouter/free")
    ai_daily_review_enabled: bool = os.getenv("AI_DAILY_REVIEW_ENABLED","true").lower()=="true"

    @property
    def gemini_api_keys(self):
        return tuple(dict.fromkeys(
            key.strip() for key in (
                self.gemini_api_key, self.gemini_api_key_2,
                self.gemini_api_key_3, self.gemini_api_key_4
            ) if key and key.strip()
        ))

    def validate(self):
        on_render = os.getenv("RENDER","").lower()=="true"
        if on_render and len(self.api_access_token) < 32:
            raise RuntimeError("Set API_ACCESS_TOKEN to a random secret of at least 32 characters in the hosting service.")
        if on_render and (not self.supabase_url or not self.supabase_secret_key):
            raise RuntimeError("Render paper trading requires SUPABASE_URL and SUPABASE_SERVICE_ROLE_KEY for durable state and event history.")
        if on_render and not self.bot_autorun:
            raise RuntimeError("Render automation requires BOT_AUTORUN=true; pause entries from the dashboard instead.")
        if on_render and self.ai_daily_review_enabled and not self.gemini_api_keys:
            raise RuntimeError("AI_DAILY_REVIEW_ENABLED=true requires at least one GEMINI_API_KEY on Render.")
        if self.api_access_token and len(self.api_access_token) < 32:
            raise ValueError("API_ACCESS_TOKEN must contain at least 32 characters.")
        if not self.paper_mode or self.live_trading_enabled:
            raise RuntimeError("Paper-only: PAPER_MODE=true and LIVE_TRADING_ENABLED=false are mandatory.")
        if self.initial_balance <= 0:
            raise ValueError("INITIAL_BALANCE must be positive.")
        for key in ("risk_per_trade","max_exposure","max_daily_loss","max_drawdown"):
            if not 0 < getattr(self,key) < 1:
                raise ValueError(f"{key} must be between 0 and 1.")
        if self.scan_interval_seconds < 60:
            raise ValueError("SCAN_INTERVAL_SECONDS must be at least 60.")
        if not 1 <= len(self.scan_symbols) <= 20:
            raise ValueError("SCAN_SYMBOLS must contain between 1 and 20 symbols.")
        if self.scan_market not in {"crypto","stock","etf","forex","commodity","index"}:
            raise ValueError("Unsupported SCAN_MARKET.")
        if min(self.fee_rate,self.spread_bps,self.slippage_bps) < 0:
            raise ValueError("Trading costs cannot be negative.")

settings=Settings()
