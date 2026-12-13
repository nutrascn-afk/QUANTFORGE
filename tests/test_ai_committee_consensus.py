import json

from backend.ai_committee import aggregate_ai_committee


def _report(verdict):
    return json.dumps({
        "assessment": "review",
        "strongest_evidence": "paper evidence",
        "main_risks": [],
        "missing_information": [],
        "verdict": verdict,
    })


def test_gemini_roles_count_as_one_provider_and_external_valid_votes_are_independent():
    result = aggregate_ai_committee(
        {"reviews": [
            {"role": "quant_strategist", "status": "complete", "report": _report("review_only")},
            {"role": "skeptical_challenger", "status": "complete", "report": _report("review_only")},
            {"role": "risk_officer", "status": "complete", "report": _report("review_only")},
        ]},
        {
            "groq": {"status": "complete", "report": _report("review_only")},
            "openrouter": {"status": "complete", "report": _report("review_only")},
        },
    )
    assert result["status"] == "complete"
    assert result["provider_count"] == 3
    assert result["reviewer_count"] == 5
    assert result["consensus"] == "review_only"
    assert result["order_authorization"] is False


def test_rejection_wins_and_disagreement_is_never_approval():
    result = aggregate_ai_committee(
        {"reviews": [
            {"role": "quant_strategist", "status": "complete", "report": _report("review_only")},
            {"role": "risk_officer", "status": "complete", "report": _report("reject_for_review")},
        ]},
        {"groq": {"status": "complete", "report": _report("review_only")}},
    )
    assert result["consensus"] == "reject_for_review"
    assert result["disagreement"] is True
    assert result["order_authorization"] is False


def test_invalid_or_freeform_model_text_does_not_count_as_a_vote():
    result = aggregate_ai_committee(
        {"reviews": [
            {"role": "quant_strategist", "status": "complete",
             "report": "Looks good; verdict: review_only"},
            {"role": "risk_officer", "status": "complete",
             "report": '{"verdict":"approve"}'},
        ]},
        {"groq": {"status": "complete", "report": "probably fine"}},
    )
    assert result["status"] == "unavailable"
    assert result["reviewer_count"] == 0
    assert len(result["failed_or_invalid_reviews"]) == 3
    assert result["consensus"] == "insufficient_data"


def test_failed_provider_does_not_count_as_independent_provider():
    result = aggregate_ai_committee(
        {"reviews": [
            {"role": "quant_strategist", "status": "complete", "report": _report("insufficient_data")},
        ]},
        {
            "groq": {"status": "budget_exhausted", "error": "quota"},
            "openrouter": {"status": "not_configured"},
        },
    )
    assert result["status"] == "partial"
    assert result["provider_count"] == 1
    assert result["consensus"] == "insufficient_data"


def test_gemini_scalar_risk_fields_are_valid_advisory_votes():
    report = json.dumps({
        "assessment": "La señal requiere cautela.",
        "strongest_evidence": "La vela cerrada confirma el patrón.",
        "main_risks": "Volatilidad elevada y datos macro incompletos.",
        "missing_information": "Falta profundidad de libro y confirmación intermercado.",
        "verdict": "review_only",
    })
    result = aggregate_ai_committee(
        {"reviews": [
            {"role": "quant_strategist", "status": "complete", "report": report},
            {"role": "risk_officer", "status": "complete", "report": report},
        ]},
        {},
    )
    assert result["status"] == "partial"
    assert result["provider_count"] == 1
    assert result["reviewer_count"] == 2
    assert result["consensus"] == "review_only"
    assert result["order_authorization"] is False


def test_committee_rejects_non_text_risk_fields_even_with_valid_verdict():
    report = json.dumps({
        "assessment": "Review",
        "strongest_evidence": "Paper evidence",
        "main_risks": {"risk": "untrusted"},
        "missing_information": ["missing"],
        "verdict": "review_only",
    })
    result = aggregate_ai_committee(
        {"reviews": [{"role": "risk_officer", "status": "complete", "report": report}]},
        {},
    )
    assert result["status"] == "unavailable"
    assert result["reviewer_count"] == 0
    assert result["failed_or_invalid_reviews"][0]["reason"] == "invalid_schema"
