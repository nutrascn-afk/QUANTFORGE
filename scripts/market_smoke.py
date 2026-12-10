"""Optional live-data smoke test. Never submits orders; only downloads public candles."""
import sys
from pathlib import Path
from dotenv import load_dotenv
load_dotenv()
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from backend.market import MarketData
from backend.indicators import validate_ohlcv

checks=[("BTC/USD","crypto"),("SPY","stock")]
provider=MarketData()
for symbol,market in checks:
    frame=validate_ohlcv(provider.candles(symbol,market,"1h",120))
    if len(frame)<60:raise RuntimeError(f"{symbol}: insufficient valid candles ({len(frame)}).")
    latest=frame.iloc[-1]
    if float(latest.close)<=0:raise RuntimeError(f"{symbol}: invalid latest close.")
    print(f"PASS {market}:{symbol} candles={len(frame)} last_close={float(latest.close):.6f} timestamp={frame.index[-1]}")
