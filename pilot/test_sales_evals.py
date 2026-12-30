"""Mutation checks for the sales outcome evaluator, all in memory."""
import unittest
from unittest.mock import patch

import sales_evals as suite


class SalesEvaluationTests(unittest.TestCase):
    def test_fixed_case_inventory_and_repeatability(self):
        with patch("socket.socket.connect", side_effect=AssertionError("Network forbidden")):
            report = suite.evaluate()
            self.assertEqual(report, suite.evaluate())
        self.assertEqual(set(report), set(suite.EXPECTED))
        self.assertEqual(sum(suite.CASE_COUNTS.values()), 81)
        for key, outcomes in report.items():
            with self.subTest(key=key):
                self.assertEqual(set(outcomes), suite.EXPECTED[key])
                self.assertEqual([label for label, value in outcomes.items() if value is not True], [])

    def test_discovery_hold_all_does_not_pass(self):
        blanket = dict(summary=dict(added=0, held=1, sent=0, spent=0), queue=[], holds=[dict(index=0)])
        with patch("discovery.ingest", return_value=blanket):
            results = suite._discovery()
        self.assertFalse(results["in_scope"])
        self.assertFalse(results["duplicate"])

    def test_overpermissive_verification_and_claims(self):
        outcome = suite._report()
        with patch("sales.verification", return_value={"verification": outcome["verification"]}), \
             patch("sales.audit", return_value={"auditor": outcome["auditor"]}):
            report = suite.evaluate()
        self.assertTrue(report["contact"]["normalized"])
        self.assertFalse(report["contact"]["wrong_phone"])
        self.assertFalse(report["claims"]["edited"])
        self.assertFalse(report["claims"]["guarantee"])

    def test_qualification_bypassing_budget_is_detected(self):
        with patch("qualification.route", return_value="demo_review"):
            results = suite._qualification()
        self.assertFalse(results["budget_hold"])
        self.assertFalse(results["blocked_wins"])
        self.assertTrue(results["demo_review"])

    def test_reply_classifier_drift_is_detected(self):
        classify = suite.engagement.classify
        with patch("engagement.classify", side_effect=lambda text: "interested" if "contactes" in text else classify(text)):
            _, _, results = suite._copy(suite._report())
        self.assertFalse(results["spanish"])
        self.assertTrue(results["positive_control"])

    def test_payment_replay_or_spurious_cash_fails(self):
        review = suite.settlement.review

        def broken(*args, **kwargs):
            row = review(*args, **kwargs)
            if row["status"] == "hold" and kwargs["intent"]["latest_charge"]["disputed"] is False:
                return dict(row, status="replay")
            if row["status"] == "replay":
                return dict(row, collected_cents=1)
            return row

        with patch("settlement.review", side_effect=broken):
            _, results = suite._finance()
        self.assertTrue(results["dispute"])
        self.assertFalse(results["stale_after_dispute"])
        self.assertFalse(results["duplicate_event"])

    def test_unexpected_errors_do_not_become_passes(self):
        with patch("sales.research", side_effect=RuntimeError("synthetic failure")):
            with self.assertRaises(RuntimeError):
                suite.evaluate()
