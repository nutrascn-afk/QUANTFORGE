import numpy as np
import pandas as pd
from backend.strategies import generate_all_signals

def test_strategy_ensemble_returns_list_for_valid_data():
 idx=pd.date_range("2025-01-01",periods=240,freq="h",tz="UTC")
 close=100+np.linspace(0,20,240)+np.sin(np.arange(240)/4)
 frame=pd.DataFrame({"open":close-.2,"high":close+1,"low":close-1,"close":close,"volume":1000},index=idx)
 result=generate_all_signals(frame,"TEST")
 assert isinstance(result,list)
 assert all(s.symbol=="TEST" for s in result)
