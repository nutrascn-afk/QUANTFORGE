from pathlib import Path


def test_keepalive_requires_complete_six_market_freshness():
    workflow = Path(".github/workflows/keepalive.yml").read_text(encoding="utf-8")

    assert '.scan_health == "healthy"' in workflow
    assert '.memory_pressure == "normal"' in workflow
    assert '.position_supervision.health == "healthy"' in workflow
    assert 'length == 6' in workflow
    assert '.scanned == .requested' in workflow
    assert '(.errors // 0) == 0' in workflow
    assert '(.stale // 0) == 0' in workflow
    assert '(.degraded // 0) == 0' in workflow


def test_keepalive_does_not_accept_only_non_stale_scan_status():
    workflow = Path(".github/workflows/keepalive.yml").read_text(encoding="utf-8")

    assert '.scan_health != "stale"' not in workflow
    assert '.memory_pressure != "critical"' not in workflow
