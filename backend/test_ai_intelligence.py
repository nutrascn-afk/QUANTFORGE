import unittest

from backend.ai_intelligence import (build_decision_intelligence, evaluate_committee_history,
    aggregate_committee_reviews, record_and_resolve_forecasts, evaluate_forecast_history)


class DecisionIntelligenceTests(unittest.TestCase):
    def test_detects_signal_forecast_conflict_and_suppresses_opportunity(self):
        result = build_decision_intelligence(
            [{"symbol": "BTC/USD", "side": "long", "confidence": .8,
              "price": 100, "stop": 95, "target": 112, "strategy": "trend"}],
            {"predictive_model": {"probability_up": .25, "probability_down": .75,
             "model_direction": "down", "calibration_status": "platt_calibrated_chronological_holdout",
             "test_samples": 100, "expected_calibration_error": .03,
             "drift": {"status": "normal"}}})
        self.assertEqual(len(result["contradictions"]), 1)
        self.assertEqual(result["contradictions"][0]["severity"], "high")
        self.assertEqual(result["opportunity_candidates"], [])
        self.assertTrue(result["safety"]["advisory_only"])

    def test_confidence_is_discounted_when_forecast_is_uncalibrated(self):
        result = build_decision_intelligence(
            [{"side": "long", "confidence": .9, "price": 100, "stop": 95, "target": 110}],
            {"forecast": {"probability_up": .7, "model_direction": "up"}})
        self.assertLess(result["signals"][0]["calibration_adjusted_confidence"], .9)
        self.assertTrue(result["forecast"]["reliability_notes"])

    def test_opportunity_requires_reward_risk_and_no_conflict(self):
        result = build_decision_intelligence(
            [{"side": "long", "confidence": .8, "price": 100, "stop": 95, "target": 112}],
            {"forecast": {"probability_up": .8, "model_direction": "up",
             "calibration_status": "platt_calibrated_chronological_holdout",
             "test_samples": 100, "expected_calibration_error": .03,
             "drift": {"status": "normal"}}})
        self.assertEqual(len(result["opportunity_candidates"]), 1)
        self.assertEqual(result["opportunity_candidates"][0]["status"], "candidate_for_human_review")

    def test_committee_evaluation_does_not_claim_accuracy_without_outcomes(self):
        result = evaluate_committee_history([
            {"kind": "ai_committee_review", "payload": {"committee_size": 3, "completed_reviews": 2}}
        ])
        self.assertEqual(result["reviews_recorded"], 1)
        self.assertEqual(result["predictive_accuracy"]["status"], "collecting_outcomes")


class MemoryStore:
    def __init__(self):
        self.events = []
    def recent(self, limit=100):
        return list(reversed(self.events))[:limit]
    def log(self, kind, payload):
        event = {"id": len(self.events) + 1, "kind": kind, "payload": payload}
        self.events.append(event)
        return event


class PhaseOneIntegrationTests(unittest.TestCase):
    def test_committee_aggregates_verdicts_and_flags_disagreement(self):
        result = aggregate_committee_reviews([
            {"role": "quant", "status": "complete", "report": '{"assessment":"review","strongest_evidence":"paper evidence","main_risks":[],"missing_information":[],"verdict":"review_only"}'},
            {"role": "challenger", "status": "complete", "report": '{"assessment":"challenge","strongest_evidence":"contradictory evidence","main_risks":["risk"],"missing_information":[],"verdict":"reject_for_review"}'},
            {"role": "risk", "status": "complete", "report": '{"assessment":"review","strongest_evidence":"paper evidence","main_risks":[],"missing_information":[],"verdict":"review_only"}'},
        ])
        self.assertEqual(result["consensus"], "reject_for_review")
        self.assertEqual(len(result["contradictions"]), 1)
        self.assertTrue(result["advisory_only"])

    def test_unparseable_committee_verdict_fails_closed(self):
        result = aggregate_committee_reviews([
            {"role": "risk", "status": "complete", "report": "No structured verdict was returned."}
        ])
        self.assertEqual(result["consensus"], "insufficient_data")

    def test_forecast_is_recorded_once_and_resolved_after_horizon(self):
        store = MemoryStore()
        forecast = {"status": "complete", "probability_up": .7, "horizon_bars": 2,
                    "model_direction": "up", "calibration_status": "platt"}
        first = record_and_resolve_forecasts(store, "BTC/USD", "crypto", "1h",
            "2026-01-01T00:00:00+00:00", 100, forecast)
        duplicate = record_and_resolve_forecasts(store, "BTC/USD", "crypto", "1h",
            "2026-01-01T00:00:00+00:00", 100, forecast)
        self.assertTrue(first["recorded"])
        self.assertFalse(duplicate["recorded"])
        early = record_and_resolve_forecasts(store, "BTC/USD", "crypto", "1h",
            "2026-01-01T01:00:00+00:00", 101, forecast)
        self.assertEqual(early["resolved"], 0)
        due = record_and_resolve_forecasts(store, "BTC/USD", "crypto", "1h",
            "2026-01-01T02:00:00+00:00", 103, forecast)
        self.assertEqual(due["resolved"], 1)
        evaluation = evaluate_forecast_history(store.recent(100))
        self.assertEqual(evaluation["resolved_forecasts"], 1)
        self.assertEqual(evaluation["accuracy"], 1.0)

    def test_forecast_metrics_are_not_claimed_before_resolved_outcomes(self):
        result = evaluate_forecast_history([])
        self.assertEqual(result["status"], "collecting_outcomes")
        self.assertIsNone(result["accuracy"])


if __name__ == "__main__":
    unittest.main()
