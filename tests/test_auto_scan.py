def test_automatic_scan_universe_covers_all_six_markets():
    import backend.main as main

    universe=main.automatic_scan_universe()
    assert set(universe)=={"crypto","forex","stock","etf","commodity","index"}
    assert all(1<=len(symbols)<=20 for symbols in universe.values())
    assert sum(len(symbols) for symbols in universe.values()) >= 56


def test_scan_all_markets_invokes_each_market_and_continues_on_errors(monkeypatch):
    import backend.main as main

    calls=[]
    logged=[]
    def fake_scan(symbols,market,timeframe):
        calls.append((market,tuple(symbols),timeframe))
        if market=="forex":
            raise RuntimeError("temporary feed error")
        return {"results":[{"symbol":symbol,"status":"ok"} for symbol in symbols]}

    monkeypatch.setattr(main,"scan",fake_scan)
    monkeypatch.setattr(main.store,"log",lambda kind,payload: logged.append((kind,payload)))

    summary=main.scan_all_markets()

    assert [market for market,_,_ in calls]==[
        "crypto","forex","stock","etf","commodity","index"
    ]
    assert all(timeframe==main.settings.scan_timeframe for _,_,timeframe in calls)
    assert summary["total_scanned"] > 0
    assert summary["total_errors"] >= 1
    assert any(kind=="auto_scan_market_error" for kind,_ in logged)
    assert any(kind=="auto_scan_cycle" for kind,_ in logged)
