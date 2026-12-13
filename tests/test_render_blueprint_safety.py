"""Deployment blueprint safety regression tests."""
from pathlib import Path
import re


def _render_env_value(key: str) -> str:
    blueprint = Path(__file__).resolve().parents[1] / "render.yaml"
    text = blueprint.read_text(encoding="utf-8")
    match = re.search(
        rf"(?m)^\s+- key: {re.escape(key)}\s*\n\s+value:\s*[\"']?([^\"'\s#]+)",
        text,
    )
    assert match is not None, f"{key} must be explicitly configured in render.yaml"
    return match.group(1).lower()


def test_render_blueprint_enforces_paper_only_mode():
    assert _render_env_value("PAPER_MODE") == "true"
    assert _render_env_value("LIVE_TRADING_ENABLED") == "false"
