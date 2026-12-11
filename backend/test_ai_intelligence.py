import unittest

from backend.ai_intelligence import build_decision_intelligence, evaluate_committee_history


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
        self.assertEqual(result["predictive_accuracy"]["status"], "not_yet_measurable")


if __name__ == "__main__":
    unittest.main()
