from datetime import datetime, timedelta, timezone

import backend.main as main


def test_auto_review_interval_uses_last_review_event_not_recent_window(monkeypatch):
    now = datetime(2026, 12, 12, 21, 24, 44, tzinfo=timezone.utc)
    last_review = now - timedelta(minutes=12)
    monkeypatch.setenv("AI_AUTO_REVIEW_INTERVAL_SECONDS", "1800")
    monkeypatch.setattr(
        main.store, "last_event",
        lambda kind: {"ts": last_review.isoformat()} if kind == "ai_auto_committee_review" else None,
    )
    monkeypatch.setattr(
        main.store, "recent",
        lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("recent window must not be used")),
    )

    assert main._automatic_ai_review_due(now=now) is False


def test_auto_review_becomes_due_after_configured_interval(monkeypatch):
    now = datetime(2026, 12, 12, 21, 24, 44, tzinfo=timezone.utc)
    last_review = now - timedelta(minutes=31)
    monkeypatch.setenv("AI_AUTO_REVIEW_INTERVAL_SECONDS", "1800")
    monkeypatch.setattr(
        main.store, "last_event",
        lambda kind: {"ts": last_review.isoformat()} if kind == "ai_auto_committee_review" else None,
    )

    assert main._automatic_ai_review_due(now=now) is True


def test_auto_review_is_due_when_no_previous_review_exists(monkeypatch):
    monkeypatch.setenv("AI_AUTO_REVIEW_INTERVAL_SECONDS", "1800")
    monkeypatch.setattr(main.store, "last_event", lambda kind: None)

    assert main._automatic_ai_review_due(
        now=datetime(2026, 12, 12, 21, 24, 44, tzinfo=timezone.utc)
    ) is True


def test_auto_review_interprets_naive_persisted_timestamp_as_utc(monkeypatch):
    now = datetime(2026, 12, 12, 21, 24, 44, tzinfo=timezone.utc)
    last_review = now - timedelta(minutes=31)
    monkeypatch.setenv("AI_AUTO_REVIEW_INTERVAL_SECONDS", "1800")
    monkeypatch.setattr(
        main.store, "last_event",
        lambda kind: {"ts": last_review.replace(tzinfo=None).isoformat()} if kind == "ai_auto_committee_review" else None,
    )

    assert main._automatic_ai_review_due(now=now) is True



def test_automatic_ai_review_runs_three_perspectives_and_persists_consensus(monkeypatch):
    import asyncio
    from types import SimpleNamespace

    import backend.main as main

    gemini = {
        "completed_reviews": 3,
        "committee_size": 3,
        "reviews": [
            {"role": "quant_strategist", "status": "complete",
             "report": '{"assessment":"review","strongest_evidence":"paper evidence","main_risks":[],"missing_information":[],"verdict":"review_only"}'},
            {"role": "skeptical_challenger", "status": "complete",
             "report": '{"assessment":"review","strongest_evidence":"paper evidence","main_risks":[],"missing_information":[],"verdict":"review_only"}'},
            {"role": "risk_officer", "status": "complete",
             "report": '{"assessment":"review","strongest_evidence":"paper evidence","main_risks":[],"missing_information":[],"verdict":"review_only"}'},
        ],
    }
    independent = {
        "providers": {
            "groq": {"status": "complete", "report": '{"assessment":"review","strongest_evidence":"paper evidence","main_risks":[],"missing_information":[],"verdict":"review_only"}'},
            "openrouter": {"status": "not_configured"},
        },
        "successful_independent_providers": 1,
    }
    stored = []
    captured_context = []
    monkeypatch.setattr(main, "latest_research", {"BTC/USD": {
        "market": "crypto", "timeframe": "1h", "data_as_of": "2026-12-12T22:00:00+00:00",
        "data_provider": "test-provider", "data_age_seconds": 5,
        "portfolio_budget": {"status": "complete"}, "gate": {"allowed": True},
        "agent_errors": {}, "specialists": {"predictive_model": {"status": "complete", "probability_up": 0.61},
            "market_regime": {"status": "complete", "regime": "bullish"}},
    }})
    monkeypatch.setattr(main, "settings", SimpleNamespace(
        gemini_api_keys=("gemini-key",), gemini_model="test-model",
        groq_api_key="groq-key", groq_model="test-groq",
        openrouter_api_key="", openrouter_model="openrouter/free",
    ))
    monkeypatch.setattr(main, "_automatic_ai_review_due", lambda: True)

    async def fake_gemini(*args):
        captured_context.append(args[1])
        return gemini

    async def fake_independent(*args):
        return independent

    monkeypatch.setattr(main, "gemini_committee_review", fake_gemini)
    monkeypatch.setattr(main, "run_independent_reviews", fake_independent)
    monkeypatch.setattr(main, "record_external_agent_run", lambda *args, **kwargs: None)
    monkeypatch.setattr(main, "build_decision_intelligence",
                        lambda signals, context: {"safety": {}})
    monkeypatch.setattr(main.store, "log", lambda kind, payload: stored.append((kind, payload)))

    result = asyncio.run(main.run_automatic_ai_review({
        "candidate_signals": [{"symbol": "BTC/USD", "side": "long", "data_as_of": "2026-12-12T22:00:00+00:00"}],
        "timeframe": "1h",
        "markets": [{"market": "crypto"}],
    }))

    assert result["status"] == "completed"
    assert result["committee_consensus"] == "review_only"
    assert result["review_coverage"] == "complete"
    assert captured_context[0]["evidence_coverage"] == 1.0
    assert captured_context[0]["candidate_evidence"][0]["specialists"]["predictive_model"]["probability_up"] == 0.61
    assert stored[-1][0] == "ai_auto_committee_review"
    payload = stored[-1][1]
    assert payload["committee_consensus"]["provider_count"] == 2
    assert payload["decision_intelligence"]["safety"]["independent_provider_count"] == 2
    assert payload["decision_intelligence"]["safety"]["risk_override"] is False
