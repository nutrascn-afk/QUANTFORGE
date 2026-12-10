from backend.store import Store

def test_pattern_memory_aggregates_realized_paper_trades(tmp_path):
 store=Store(str(tmp_path/"memory.sqlite"))
 store.log("trade",{"strategy":"TREND_EMA_RSI","symbol":"BTC/USDT","pnl":12.5})
 store.log("trade",{"strategy":"TREND_EMA_RSI","symbol":"BTC/USDT","pnl":-2.5})
 store.log("signal",{"symbol":"BTC/USDT"})
 patterns=store.pattern_memory()
 assert len(patterns)==1
 assert patterns[0]["trades"]==2
 assert patterns[0]["wins"]==1
 assert patterns[0]["win_rate"]==0.5
 assert patterns[0]["net_pnl"]==10.0
