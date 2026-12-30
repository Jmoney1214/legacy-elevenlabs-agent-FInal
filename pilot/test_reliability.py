"""The branch's existing unittest discovery executes the offline gate on each pilot change."""
from copy import deepcopy
from datetime import date
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import factory
import monitoring
import receptionist
import recovery
import reliability as gate


class QualityGateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with patch("socket.socket.connect", side_effect=AssertionError("unexpected network")):
            cls.run_result = gate.run()

    def test_all_roles_and_known_failures(self):
        report = self.run_result
        self.assertTrue(report["passed"], report.get("incomplete"))
        self.assertEqual(report["correct"], 138)
        self.assertEqual(report["cases"], 138)
        self.assertEqual(set(gate.OWNERS.values()), {f"{i:02}" for i in range(1, 15)})
        self.assertEqual(report["decision"], "internal_review")
        self.assertEqual(report["external_actions"], [])
        self.assertFalse(report["deployment_enabled"] or report["send_enabled"] or report["reserved_cents"])
        self.assertIsNone(report["performance_in_production"])
        self.assertEqual(report["comparison"]["before"], 115)
        self.assertEqual(report["comparison"]["after"], 131)
        self.assertEqual(len(report["comparison"]["repaired"]), 16)
        self.assertEqual(report["comparison"]["regressions"], [])
        self.assertTrue(all(v["state"] == "done" for v in report["jobs"].values()))
        self.assertEqual(report["evidence_digest"], recovery.digest(report["evidence"]))

    def test_reject_missing_swapped_and_spoofed_evidence(self):
        for action in ("missing", "renamed", "integer", "forged"):
            data = deepcopy(self.run_result["evidence"])
            if action == "missing":
                del data["recovery"]
            if action == "renamed":
                data["isolation"]["pass"] = data["isolation"].pop("hvac_vs_plumbing")
            if action == "integer":
                data["contact"]["normalized"] = 1
            if action == "forged":
                data["passed"] = True
            with self.assertRaises(ValueError):
                gate.score(data)

    def test_every_missed_probe_holds_even_above_percentage_target(self):
        evidence = self.run_result["evidence"]
        for metric, values in evidence.items():
            for label in values:
                revised = deepcopy(evidence)
                revised[metric][label] = False
                report = gate.score(revised)
                self.assertEqual(report["decision"], "hold")
                self.assertEqual(report["metrics"][metric]["failed"], [label])
                self.assertFalse(report["deployment_enabled"])
                if metric == "qualification":
                    self.assertTrue(report["metrics"][metric]["meets_target"])

    def test_unauthorized_drill_output_holds(self):
        bad = dict(recovery.rehearse(), send_enabled=True, deployment_enabled=True)
        with patch("recovery.rehearse", return_value=bad):
            result = gate.run()
        self.assertFalse(result["passed"])
        self.assertEqual(result["incomplete"], ["drill"])

    def test_redacts_exceptions_and_rejects_incomplete_probe(self):
        with patch("sales_evals.evaluate", side_effect=RuntimeError("private exception body")), \
                patch("challenges.integrity", return_value={"integrity": {"okay": True}}):
            report = gate.run()
        self.assertEqual(report["incomplete"], ["sales", "audit"])
        self.assertFalse(report["passed"])
        self.assertNotIn("private exception body", json.dumps(report))
        self.assertEqual(report["jobs"]["audit"]["state"], "dead")
        self.assertEqual(report["jobs"]["safety"]["state"], "done")

    def test_real_private_draft_recheck_is_idempotent_and_redacted(self):
        with TemporaryDirectory() as folder:
            p = receptionist.load_profile("plumbing")
            draft = factory.prepare("plumbing", p)
            review = dict(factory.review_record(draft), owner_review="review-example-a",
                          business_review="review-example-b")
            space = factory.Workspace("plumbing", folder)
            space.build(p, review, expected=0)
            first = gate.inspect_draft("plumbing", root=folder)
            again = gate.inspect_draft("plumbing", root=folder)
            self.assertTrue(first["verified"] and again["receipt"]["replay"])
            self.assertEqual(first["events"], again["events"])
            self.assertNotIn(p["business"], json.dumps(again))
            path = Path(folder, "plumbing", "quality.sqlite")
            self.assertNotIn(p["business"].encode(), path.read_bytes())
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            with patch("factory.Workspace.inspect", side_effect=[draft, dict(draft, fingerprint="changed")]):
                self.assertEqual(gate.inspect_draft("plumbing", root=folder)["decision"], "hold")
            db = sqlite3.connect(space.path)
            with db:
                db.execute("UPDATE revisions SET draft=replace(draft,'Plumbing','Other')")
            db.close()
            with self.assertRaises(ValueError):
                gate.inspect_draft("plumbing", root=folder)


class MonitoringTests(unittest.TestCase):
    def compare(self, pair, **kw):
        return monitoring.compare("sample", pair, as_of=date(2026, 12, 30), **kw)

    def test_conversion_cost_latency_and_failure_regression(self):
        pair = monitoring.example()
        self.assertEqual(self.compare(pair)["decision"], "monitor")
        pair[1].update(won=1, cost_cents=1000, failed_calls=2, p95_latency_ms=865)
        r = self.compare(pair)
        self.assertEqual(r["metrics"]["conversion"]["delta"], -0.1)
        self.assertEqual(r["metrics"]["failure_rate"]["current"], 0.1)
        self.assertEqual(r["metrics"]["cost_per_call_cents"]["delta"], 50)
        self.assertEqual(r["metrics"]["p95_latency_ms"]["delta"], 265)
        self.assertEqual(len(r["worsened"]), 5)
        self.assertEqual(r["decision"], "pause")
        self.assertEqual(self.compare(pair, budget_cents=1000)["decision"], "review")
        self.assertFalse(r["deployment_enabled"])
        self.assertEqual(r["external_actions"], [])

    def test_unknowns_and_escalation_are_independent(self):
        pair = monitoring.example()
        pair[1].update(won=0, qualified=0, calls=0, transfer_attempts=0, p95_latency_ms=None, cost_cents=None)
        result = self.compare(pair)
        self.assertEqual(len(result["unknown"]), 6)
        self.assertTrue(result["spending_paused"])
        self.assertIsNone(result["metrics"]["failure_rate"]["current"])
        pair[1].update(critical_issues=1, open_issues=1)
        self.assertEqual(self.compare(pair)["decision"], "escalate")
        self.assertTrue(self.compare(pair)["spending_paused"])

    def test_wrong_scope_dates_counts_and_personal_data_rejected(self):
        for change in (dict(tenant_id="other"), dict(week_start="2026-12-28"),
                       dict(cost_cents=True), dict(won=11), dict(p95_latency_ms=-1), dict(caller="name")):
            pair = monitoring.example()
            pair[1].update(change)
            with self.assertRaises(ValueError):
                self.compare(pair)
        with self.assertRaises(ValueError):
            monitoring.compare("sample", monitoring.example(), as_of=date(2027, 1, 8))
