"""Failure injection for the private Section 8 guard."""
from contextlib import closing
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock

import recovery
import settlement
from test_settlement import sample


class RecoveryTests(TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "test.sqlite"
        self.now = 100
        self.db = sqlite3.connect(self.path)
        self.addCleanup(self.db.close)
        self.guard = recovery.Guard(self.db, clock=lambda: self.now, sleep=self.wait)
        self.task = ("sample", "prepare", {"fixture": "fictional"})

    def wait(self, seconds):
        self.now += seconds

    def test_rehearsal(self):
        report = recovery.rehearse()
        self.assertTrue(report["passed"])
        self.assertEqual(len(report["checks"]), 7)
        self.assertTrue(all(v is True for v in report["checks"].values()))
        self.assertEqual(report["external_actions"], [])

    def test_transient_backoff_and_restart(self):
        work = Mock(side_effect=[recovery.Transient, recovery.Transient, "ok"])
        first = self.guard.run(*self.task, work)
        self.assertEqual(first["retry_at"], 101)
        self.assertTrue(self.guard.run(*self.task, work)["replay"])
        with closing(sqlite3.connect(self.path)) as db:
            persisted = recovery.Guard(db, clock=lambda: self.now, sleep=self.wait)
            final = persisted.complete(*self.task, work)
            self.assertEqual(final["state"], "done")
            self.assertEqual(final["digest"], recovery.digest("ok"))
            self.assertEqual(self.now, 103)
        self.assertEqual(work.call_count, 3)
        self.assertTrue(self.guard.run(*self.task, work)["replay"])
        self.assertEqual(work.call_count, 3)

    def test_conflicting_digest_kind_and_cost_do_not_execute(self):
        work = Mock(return_value={"ok": True})
        self.guard.run(*self.task, work)
        with self.assertRaises(ValueError):
            self.guard.run("sample", "prepare", {"fixture": False}, work)
        with self.assertRaises(ValueError):
            self.guard.run(*self.task, work, kind="payment")
        with self.assertRaises(ValueError):
            self.guard.run(*self.task, work, cost_cents=1)
        self.assertEqual(work.call_count, 1)
        self.assertFalse(self.guard.run("other", "prepare", self.task[2], work)["replay"])
        self.assertEqual(work.call_count, 2)

    def test_reduced_pool_enforced_across_connections(self):
        throttle = Mock(side_effect=recovery.RateLimited)
        self.guard.complete(*self.task, throttle)
        self.assertEqual(self.guard.status()["capacity"], 1)
        worker = Mock(return_value="ok")
        with closing(sqlite3.connect(self.path)) as db:
            peer = recovery.Guard(db, clock=lambda: self.now)
            observed = []

            def concurrent():
                for key in ("outer", "other"):
                    observed.append(peer.run("sample", key, {}, worker)["state"])
                return "done"

            self.guard.run("sample", "outer", {}, concurrent)
            self.assertEqual(observed, ["busy", "busy"])
            worker.assert_not_called()
            self.assertEqual(peer.run("sample", "other", {}, worker)["state"], "done")
            worker.assert_called_once()

    def test_crash_and_lease_expiry_never_replay(self):
        crashed = Mock(side_effect=KeyboardInterrupt)
        with self.assertRaises(KeyboardInterrupt):
            self.guard.run(*self.task, crashed)
        self.assertEqual(self.guard.run(*self.task, crashed)["state"], "busy")
        self.wait(self.guard.LEASE)
        with closing(sqlite3.connect(self.path)) as db:
            peer = recovery.Guard(db, clock=lambda: self.now)
            self.assertEqual(peer.run(*self.task, crashed)["state"], "hold")
            self.assertEqual(peer.history(*self.task[:2])[-1]["event"], "lost_worker")
        crashed.assert_called_once()

    def test_late_worker_cannot_overwrite_hold(self):
        result = self.guard.run(*self.task, lambda: self.wait(200))
        self.assertEqual(result["state"], "hold")
        self.assertIsNone(result["digest"])
        self.assertEqual(self.guard.status()["states"], {"hold": 1})

    def test_payment_snapshots_fail_closed(self):
        fixture = sample()
        fixture["intent"]["amount_received"] = 1
        with closing(sqlite3.connect(":memory:")) as ledger:
            work = Mock(side_effect=lambda: settlement.review(ledger, **fixture))
            for _ in range(2):
                result = self.guard.complete(*self.task, work, kind="payment")
                self.assertEqual(result["state"], "hold")
            self.assertEqual(self.guard.history(*self.task[:2])[-1]["event"], "reconcile_payment")
            work.assert_called_once()
            # Changing the guard key must not lift the underlying settlement hold.
            retry = lambda: settlement.review(ledger, **sample())
            self.assertEqual(self.guard.run("sample", "new-key", {}, retry, kind="payment")["state"], "hold")
        with closing(sqlite3.connect(":memory:")) as independent_ledger:
            valid = lambda: settlement.review(independent_ledger, **sample())
            evidence = self.guard.run("independent-fixture", "separate-review", {}, valid, kind="payment")
            self.assertEqual(evidence["state"], "done")
            self.assertNotIn("payment_verified", evidence)

    def test_stale_payment_cache_cannot_erase_dispute(self):
        with closing(sqlite3.connect(":memory:")) as ledger:
            clean = Mock(side_effect=lambda: settlement.review(ledger, **sample()))
            bad = sample()
            bad["intent"]["latest_charge"]["disputed"] = True
            self.assertEqual(self.guard.run(*self.task, clean, kind="payment")["state"], "done")
            held = self.guard.run("sample", "dispute", {}, lambda: settlement.review(ledger, **bad), kind="payment")
            self.assertEqual(held["state"], "hold")
            replay = self.guard.run(*self.task, clean, kind="payment")
            self.assertEqual(replay["state"], "hold")
            self.assertIsNone(replay["digest"])
            clean.assert_called_once()

    def test_reject_surplus_payment_fields_and_mismatched_reason(self):
        with closing(sqlite3.connect(":memory:")) as ledger:
            output = settlement.review(ledger, **sample())
            for i, change in enumerate([dict(disputed=True),dict(send_enabled=True),dict(use="live"),
                                        dict(reason="already_reviewed")]):
                work = Mock(return_value=dict(output, **change))
                r = self.guard.run("sample", "bad-payment-" + str(i), {}, work, kind="payment")
                self.assertEqual(r["state"], "hold")

    def test_ambiguous_timeout_is_not_retryable(self):
        for index, exception in enumerate((TimeoutError, recovery.Uncertain)):
            work = Mock(side_effect=exception)
            args = ("sample", str(index), {})
            self.assertEqual(self.guard.complete(*args, work)["state"], "hold")
            with self.assertRaises(ValueError):
                self.guard.repair(*args, work, cause="dependency", review="review-hold",
                                  expected_digest=recovery.digest("ok"))
            work.assert_called_once()

    def test_real_budget_reservation_is_conservative_and_sticky(self):
        with closing(sqlite3.connect(":memory:")) as db:
            g = recovery.Guard(db, budget_cents=5, clock=lambda: self.now, sleep=self.wait)
            work = Mock(side_effect=recovery.Transient)
            self.assertEqual(g.complete(*self.task, work, cost_cents=3)["state"], "paused")
            status = g.status()
            self.assertEqual(status["reserved_cents"], 3)
            self.assertTrue(status["paused"])
            work.assert_called_once()
            with self.assertRaises(ValueError):
                recovery.Guard(db, budget_cents=12)
            peer = recovery.Guard(db, budget_cents=5, clock=lambda: self.now)
            self.assertEqual(peer.run("sample", "free", {}, work)["state"], "paused")
            work.assert_called_once()

    def test_repair_demands_evidence_and_independent_oracle(self):
        bad = Mock(side_effect=ValueError("caller details"))
        self.assertEqual(self.guard.complete(*self.task, bad)["state"], "dead")
        bad.assert_called_once()
        proof = dict(cause="configuration", review="review-synthetic", expected_digest=recovery.digest("ok"))
        with self.assertRaises(ValueError):
            self.guard.repair(*self.task, bad, **dict(proof, cause=""))
        result = self.guard.repair(*self.task, lambda: "different", **proof)
        self.assertEqual(result["state"], "dead")
        self.assertIsNone(result["digest"])
        with self.assertRaises(ValueError):
            self.guard.repair(*self.task, lambda: "ok", **proof)
        result = self.guard.repair(*self.task, lambda: "ok", **dict(proof, review="review-fresh"))
        self.assertEqual(result["state"], "done")
        self.assertEqual(result["digest"], proof["expected_digest"])
        self.assertEqual(self.guard.history(*self.task[:2])[-1]["event"], "repaired")
        data = " ".join(self.db.iterdump())
        for text in ("caller details", "fictional", "review-synthetic", "different", "sample"):
            self.assertNotIn(text, data)

    def test_reject_bad_parameters_without_committing_existing_transaction(self):
        for invalid in (False, -1, "2", 3.0):
            with self.assertRaises(ValueError):
                self.guard.run(*self.task, lambda: None, cost_cents=invalid)
        self.db.execute("BEGIN")
        with self.assertRaises(ValueError):
            self.guard.run(*self.task, lambda: None)
        self.assertTrue(self.db.in_transaction)
