import unittest

from success import assess, example


class SuccessTests(unittest.TestCase):
    tenant = "qa-office"

    def setUp(self):
        self.rows = example(self.tenant)

    def report(self, **counts):
        self.rows[1].update(counts)
        result = assess(self.tenant, self.rows)
        self.assertEqual(result["external_actions"], [])
        self.assertIs(result["send_enabled"], False)
        self.assertEqual(result["use"], "internal_only")
        self.assertIn("renewal_intent", result["unknowns"])
        self.assertTrue(result["next"])
        return result

    def test_repeatable_isolated_report(self):
        result = self.report()
        self.assertEqual(result, self.report())
        self.assertEqual(result["status"], "monitor")
        self.assertEqual(result["issues"], [])
        self.assertEqual(result["retention_signals"], [])
        result["current"]["calls"] = 0
        self.assertEqual(self.rows[1]["calls"], 20)

    def test_tenant_boundary(self):
        for tenant in (None, "x@company.com", "../x", "a" * 49, "ABC", ""):
            with self.subTest(tenant=tenant), self.assertRaises(ValueError):
                assess(tenant, example(tenant))
        for index in (0, 1):
            rows = example(self.tenant)
            rows[index]["tenant_id"] = "other-tenant"
            with self.assertRaises(ValueError):
                assess(self.tenant, rows)

    def test_exact_shape_and_week_adjacency(self):
        for values in (None, self.rows[:1], self.rows * 2, self.rows[::-1], [None, self.rows[1]]):
            with self.assertRaises(ValueError):
                assess(self.tenant, values)
        for value in ("2026-12-14", "2026-12-28", "2026-12-20", "20261221", "2026-02-31", 1):
            with self.subTest(value=value), self.assertRaises(ValueError):
                self.report(week_start=value)
        with self.assertRaises(ValueError):
            self.report(week_start="2026-12-21", transcript="private")
        self.rows = example(self.tenant)
        del self.rows[0]["failed_calls"]
        with self.assertRaises(ValueError):
            self.report()

    def test_invalid_counts(self):
        for edit in (dict(calls=True), dict(open_issues=-1), dict(calls=20.0),
                     dict(calls=100_000_001), dict(calls="20"), dict(failed_calls=21),
                     dict(transfer_attempts=21), dict(failed_transfers=6), dict(critical_issues=1)):
            with self.subTest(edit=edit), self.assertRaises(ValueError):
                assess(self.tenant, [self.rows[0], dict(self.rows[1], **edit)])

    def test_critical_or_total_failure_escalates(self):
        for edit in (dict(open_issues=1, critical_issues=1), dict(failed_calls=20),
                     dict(failed_transfers=5)):
            self.rows = example(self.tenant)
            self.assertEqual(self.report(**edit)["status"], "escalate")

    def test_unknown_rate_is_not_a_success(self):
        report = self.report(calls=0, transfer_attempts=0)
        self.assertEqual(report["status"], "review")
        self.assertIn("failed_calls_rate_trend", report["unknowns"])
        self.assertIn("failed_transfers_rate_trend", report["unknowns"])
        self.assertEqual(report["retention_signals"], ["lower_usage"])

    def test_rate_comparison_and_open_issues(self):
        self.rows[0].update(failed_calls=2, failed_transfers=1)
        report = self.report(calls=40, failed_calls=4, transfer_attempts=10,
                             failed_transfers=3, open_issues=1)
        self.assertEqual(report["status"], "review")
        self.assertIn("open_issues", report["issues"])
        self.assertEqual(report["retention_signals"], ["growing_backlog", "failed_transfers_rate_increased"])
