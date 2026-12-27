from pathlib import Path


def test_keepalive_requires_healthy_position_supervision():
    workflow = (
        Path(__file__).resolve().parents[1]
        / ".github"
        / "workflows"
        / "keepalive.yml"
    ).read_text(encoding="utf-8")

    assert '.position_supervision.health == "healthy"' in workflow


def test_keepalive_requires_fresh_market_scan():
    workflow = (
        Path(__file__).resolve().parents[1]
        / ".github"
        / "workflows"
        / "keepalive.yml"
    ).read_text(encoding="utf-8")

    assert '.scan_health == "healthy"' in workflow

def test_keepalive_requires_all_six_markets_fresh_and_complete():
    workflow = (
        Path(__file__).resolve().parents[1]
        / ".github"
        / "workflows"
        / "keepalive.yml"
    ).read_text(encoding="utf-8")

    assert ".scan_markets | length == 6" in workflow
    assert ".scanned == .requested" in workflow
    assert ".errors == 0" in workflow
    assert ".stale == 0" in workflow
    assert ".degraded == 0" in workflow
