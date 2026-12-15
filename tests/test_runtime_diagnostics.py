from datetime import datetime, timezone, timedelta


def test_position_supervision_health_reports_recent_history_gap_as_degraded(monkeypatch):
    import backend.main as main

    now = datetime.now(timezone.utc)
    monkeypatch.setattr(main, "last_position_supervision_cycle", {
        "ts": now.isoformat(),
        "positions_seen": 3,
        "checked": 2,
        "processed_bars": 2,
        "errors": 1,
        "stale_data": 0,
        "history_gaps": 1,
        "closed": 0,
    })

    result = main.position_supervision_status(now)

    assert result["health"] == "degraded"
    assert result["positions_seen"] == 3
    assert result["history_gaps"] == 1
    assert result["checked"] == 2


def test_position_supervision_health_reports_stale_cycle(monkeypatch):
    import backend.main as main

    now = datetime.now(timezone.utc)
    monkeypatch.setattr(main, "last_position_supervision_cycle", {
        "ts": (now - timedelta(seconds=181)).isoformat(),
        "positions_seen": 1,
        "checked": 1,
        "errors": 0,
        "stale_data": 0,
        "history_gaps": 0,
    })

    result = main.position_supervision_status(now)

    assert result["health"] == "stale"
    assert result["age_seconds"] >= 181


def test_position_supervision_health_reports_clean_cycle_as_healthy(monkeypatch):
    import backend.main as main

    now = datetime.now(timezone.utc)
    monkeypatch.setattr(main, "last_position_supervision_cycle", {
        "ts": now.isoformat(),
        "positions_seen": 2,
        "checked": 4,
        "processed_bars": 4,
        "errors": 0,
        "stale_data": 0,
        "history_gaps": 0,
        "closed": 0,
    })

    result = main.position_supervision_status(now)

    assert result["health"] == "healthy"
    assert result["positions_seen"] == 2
    assert result["history_gaps"] == 0



def test_operations_status_exposes_blocked_entry_gate_for_supervision_gap(monkeypatch):
    import backend.main as main

    now = datetime.now(timezone.utc)
    monkeypatch.setattr(main, "last_position_supervision_cycle", {
        "ts": now.isoformat(),
        "positions_seen": 1,
        "checked": 0,
        "processed_bars": 0,
        "errors": 1,
        "stale_data": 0,
        "history_gaps": 1,
        "closed": 0,
    })
    monkeypatch.setattr(main.broker, "positions", {"LTC/USD": object()})
    monkeypatch.setattr(main.store, "recent", lambda limit: [])
    monkeypatch.setattr(main, "agent_status", lambda: {"agents": []})
    monkeypatch.setattr(main, "automatic_scan_universe", lambda: {"crypto": ["BTC/USD"]})
    monkeypatch.setattr(main, "scan_runtime_status", lambda: {"age_seconds": 0, "health": "healthy"})
    monkeypatch.setattr(main, "runtime_memory_status", lambda: {})
    monkeypatch.setattr(main.market_data, "cache_status", lambda: {})
    monkeypatch.setattr(main.cloud_store, "status", lambda: {"enabled": True})
    monkeypatch.setattr(main, "latest_research", {})

    result = main.operations_status()
    supervision = result["position_supervision_status"]

    assert supervision["health"] == "degraded"
    assert supervision["open_positions"] == 1
    assert supervision["new_entries_allowed"] is False
    assert supervision["history_gaps"] == 1
    assert "history gap" in supervision["entry_block_reason"]
