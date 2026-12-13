from pathlib import Path


def test_render_blueprint_declares_supabase_secrets_as_external_values():
    blueprint = (Path(__file__).resolve().parents[1] / "render.yaml").read_text()
    assert "- key: SUPABASE_URL\n        sync: false" in blueprint
    assert "- key: SUPABASE_SERVICE_ROLE_KEY\n        sync: false" in blueprint
    assert "SUPABASE_SERVICE_ROLE_KEY\n        value:" not in blueprint


def test_render_blueprint_keeps_paper_only_guardrails():
    blueprint = (Path(__file__).resolve().parents[1] / "render.yaml").read_text()
    assert '- key: PAPER_MODE\n        value: "true"' in blueprint
    assert '- key: LIVE_TRADING_ENABLED\n        value: "false"' in blueprint
