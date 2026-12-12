"""Optional live-data smoke test. Never submits orders; only downloads and analyzes public candles."""
import sys,math
from pathlib import Path
from dotenv import load_dotenv
load_dotenv()
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from backend.market import MarketData
from backend.indicators import validate_ohlcv
from backend.strategies import generate_all_signals
from backend.backtest import run_backtest

checks=[("BTC/USD","crypto"),("EURUSD=X","forex"),("AAPL","stock"),("SPY","etf"),("GC=F","commodity"),("^GSPC","index")]
provider=MarketData()
for symbol,market in checks:
    frame=validate_ohlcv(provider.candles(symbol,market,"1h",120))
    if len(frame)<60:raise RuntimeError(f"{symbol}: insufficient valid candles ({len(frame)}).")
    latest=frame.iloc[-1]
    if float(latest.close)<=0:raise RuntimeError(f"{symbol}: invalid latest close.")
    signals=generate_all_signals(frame,symbol)
    result=run_backtest(frame)
    if not math.isfinite(result["final_equity"]) or not math.isfinite(result["max_drawdown"]):
        raise RuntimeError(f"{symbol}: backtest produced non-finite metrics.")
    print(f"PASS {market}:{symbol} candles={len(frame)} last_close={float(latest.close):.6f} timestamp={frame.index[-1]} signals={len(signals)} backtest_return={result['return_pct']}% trades={result['trades']}")
