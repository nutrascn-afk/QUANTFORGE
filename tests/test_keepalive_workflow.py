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
