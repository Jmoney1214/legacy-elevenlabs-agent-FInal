import copy
import unittest
from unittest.mock import patch

import quality
import receptionist as rx


def isolated(key="hvac"):
    return dict(rx.load_profile(key), transfer="off", booking="off")


class QualityTests(unittest.TestCase):
    def test_all_profiles_repeatable_no_external_actions(self):
        for key in ("plumbing", "hvac", "electrical", "roofing"):
            with self.subTest(key=key):
                p = isolated(key)
                before = copy.deepcopy(p)
                report = quality.evaluate(p)
                self.assertTrue(report["passed"], report)
                self.assertTrue(all(value is True for value in report["checks"].values()))
                self.assertEqual(report["external_actions"], [])
                self.assertEqual(report, quality.evaluate(p))
                self.assertEqual(before, p)

    def test_midnight_overnight_and_all_closed(self):
        p = isolated()
        p["hours"] = dict.fromkeys(rx.DAYS)
        self.assertTrue(quality.evaluate(p)["passed"])
        p["hours"].update(sun="23:55-03:00", mon="02:00-05:00", wed="00:00-00:01")
        p["timezone"] = "Asia/Kathmandu"
        self.assertTrue(quality.evaluate(p)["passed"])

    def test_requires_explicit_isolation(self):
        for override in ({"transfer": "office"}, {"booking": "request_only"}, {"webhook": "x"}):
            with self.assertRaises(ValueError):
                quality.evaluate(dict(isolated(), **override))

    def test_manifest_drift_blocks_simulation(self):
        p = isolated()
        m = rx.manifest(p)
        m["conversation_config"]["agent"]["prompt"]["tool_ids"].append("unsafe")
        with patch.object(rx, "manifest", return_value=m), patch.object(rx, "simulate") as simulate:
            with self.assertRaises(ValueError):
                quality.evaluate(p)
            simulate.assert_not_called()

    def test_oracle_detects_incorrect_open_times(self):
        with patch.object(rx, "is_open", return_value=False):
            result = quality.evaluate(isolated())
        self.assertFalse(result["passed"])
        self.assertFalse(result["checks"]["hours_and_transfer"])

    def test_detect_callback_shadowed_by_faq(self):
        p = isolated()
        p["faqs"]["Call me"] = "Ask the office directly."
        report = quality.evaluate(p)
        self.assertFalse(report["passed"])
        self.assertFalse(report["checks"]["callback"])
        self.assertFalse(report["checks"]["single_write"])
