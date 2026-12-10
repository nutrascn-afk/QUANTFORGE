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

def test_market_data_freshness_blocks_158_minute_old_hourly_candles():
    from datetime import datetime, timedelta, timezone
    import backend.main as main

    now = datetime(2026, 12, 10, 23, 7, tzinfo=timezone.utc)
    stale = main.market_data_freshness(now - timedelta(minutes=158), "1h", now=now)
    fresh = main.market_data_freshness(now - timedelta(minutes=59), "1h", now=now)

    assert stale["stale"] is True
    assert stale["max_age_seconds"] == 7200
    assert fresh["stale"] is False


def test_agent_idle_and_insufficient_data_are_not_degraded():
    import backend.main as main

    assert main.agent_health_status("idle") == "idle"
    assert main.agent_health_status("insufficient_data") == "idle"
    assert main.agent_health_status("complete") == "active"
    assert main.agent_health_status("error") == "degraded"

# Keep freshness and idle-state regression checks in the normal backend CI suite.
