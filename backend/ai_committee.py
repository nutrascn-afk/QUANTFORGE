"""Strict, auditable consensus for advisory AI reviews.

Model output is untrusted. Only explicit, schema-valid JSON verdicts count as
votes; free-form text can never be interpreted as approval or authorization.
"""
from __future__ import annotations

import json
import re
from typing import Any

_ALLOWED_VERDICTS = {"review_only", "reject_for_review", "insufficient_data"}


def parse_committee_report(report: Any) -> tuple[str | None, str | None]:
    """Parse only bounded advisory verdicts while tolerating text/list risk fields."""
    if not isinstance(report, str) or not report.strip():
        return None, "empty_report"
    raw = report.strip()
    if raw.startswith("```"):
        raw = re.sub(r"^```(?:json)?\s*", "", raw, flags=re.IGNORECASE)
        raw = re.sub(r"\s*```$", "", raw)
    try:
        payload = json.loads(raw)
    except (TypeError, ValueError):
        # Permit harmless prose around a single JSON object, but never regex
        # match a verdict from arbitrary prose.
        start, end = raw.find("{"), raw.rfind("}")
        if start < 0 or end <= start:
            return None, "invalid_json"
        try:
            payload = json.loads(raw[start:end + 1])
        except (TypeError, ValueError):
            return None, "invalid_json"
    if not isinstance(payload, dict):
        return None, "invalid_schema"
    def valid_text_or_text_list(value: Any) -> bool:
        # Gemini sometimes serializes concise risk fields as prose strings even
        # when the requested JSON contract permits a list. Accept either form,
        # but reject numbers, objects, and lists containing non-text values.
        if isinstance(value, str):
            return bool(value.strip())
        return isinstance(value, list) and all(
            isinstance(item, str) and item.strip() for item in value
        )

    if (not isinstance(payload.get("assessment"), str)
            or not payload["assessment"].strip()
            or not isinstance(payload.get("strongest_evidence"), str)
            or not payload["strongest_evidence"].strip()
            or not valid_text_or_text_list(payload.get("main_risks"))
            or not valid_text_or_text_list(payload.get("missing_information"))):
        return None, "invalid_schema"
    verdict = str(payload.get("verdict", "")).strip().lower()
    if verdict not in _ALLOWED_VERDICTS:
        return None, "invalid_verdict"
    return verdict, None


def aggregate_ai_committee(gemini: dict | None, independent_reviews: dict | None) -> dict:
    """Combine valid Gemini perspectives and independent provider reviews.

    Three Gemini role prompts still represent one provider. Groq/OpenRouter
    count only when the provider completed and returned a valid JSON verdict.
    This result is informational only and never controls PaperBroker.
    """
    votes = []
    failures = []
    providers = set()

    gemini = gemini if isinstance(gemini, dict) else {}
    for review in gemini.get("reviews", []) or []:
        if not isinstance(review, dict):
            continue
        role = str(review.get("role") or "gemini_reviewer")
        if review.get("status") != "complete":
            failures.append({"provider": "gemini", "reviewer": role,
                             "reason": str(review.get("error") or "review_failed")[:120]})
            continue
        verdict, error = parse_committee_report(review.get("report"))
        if error:
            failures.append({"provider": "gemini", "reviewer": role, "reason": error})
            continue
        providers.add("gemini")
        votes.append({"provider": "gemini", "reviewer": role, "verdict": verdict})

    independent_reviews = independent_reviews if isinstance(independent_reviews, dict) else {}
    for provider in ("groq", "openrouter"):
        result = independent_reviews.get(provider)
        if not isinstance(result, dict) or result.get("status") in (None, "not_configured"):
            continue
        if result.get("status") != "complete":
            failures.append({"provider": provider,
                             "reviewer": provider,
                             "reason": str(result.get("error") or result.get("status"))[:120]})
            continue
        verdict, error = parse_committee_report(result.get("report"))
        if error:
            failures.append({"provider": provider, "reviewer": provider, "reason": error})
            continue
        providers.add(provider)
        votes.append({"provider": provider, "reviewer": provider, "verdict": verdict})

    verdicts = {vote["verdict"] for vote in votes}
    if "reject_for_review" in verdicts:
        consensus = "reject_for_review"
    elif verdicts == {"insufficient_data"}:
        consensus = "insufficient_data"
    elif len(verdicts) > 1:
        consensus = "mixed_review_required"
    elif verdicts == {"review_only"}:
        consensus = "review_only"
    else:
        consensus = "insufficient_data"

    provider_count = len(providers)
    if not votes:
        status = "unavailable"
    elif provider_count >= 2:
        status = "complete"
    else:
        status = "partial"

    return {
        "status": status,
        "consensus": consensus,
        "reviewer_count": len(votes),
        "provider_count": provider_count,
        "providers": sorted(providers),
        "votes": votes,
        "failed_or_invalid_reviews": failures,
        "disagreement": len(verdicts) > 1,
        "advisory_only": True,
        "paper_only": True,
        "order_authorization": False,
        "risk_override": False,
        "policy": "A review_only consensus is not trade approval. AI outputs never create, authorize, block, or execute orders; deterministic risk controls remain authoritative.",
    }
