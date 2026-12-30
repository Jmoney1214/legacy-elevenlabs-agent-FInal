import json
import sqlite3
from tempfile import TemporaryDirectory
from pathlib import Path
import unittest
from unittest.mock import patch

import architecture as arch
import crm
import oversight
import pipeline
import sales


class ArchitectureTests(unittest.TestCase):
    def setUp(self):
        self.db = sales.open_store(":memory:")
        self.addCleanup(self.db.close)
        self.work = arch.Workbench(self.db, "2026-12-29")
        self.rows = arch.synthetic_batch(self.work)
        self.lid = self.rows[0]["id"]

    def test_graph_and_work_tree(self):
        done = set()
        for role in arch.plan()["roles"]:
            self.assertTrue(set(role["depends_on"]) <= done)
            done.add(role["id"])
        self.assertEqual(done, {f"{i:02}" for i in range(1,15)})
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM tasks").fetchone()[0], 24)
        self.assertEqual(arch.plan()["budget_usd"], 0)
        with self.assertRaises(ValueError):
            sales.run(self.db, [], self.work.day, workers=5)

    def test_no_network_even_on_full_path(self):
        with patch("socket.socket.connect", side_effect=AssertionError("unexpected connection")):
            report = arch.rehearse()
        self.assertEqual(report["external_actions"], [])
        self.assertFalse(report["payment_verified"] or report["live"])
        self.assertEqual(len(report["outcomes"]), 4)
        self.assertTrue(all(r["checks"] == 19 and r["opt_out"] == "blocked" for r in report["outcomes"]))
        self.assertTrue(all(r["package_checks"] == 14 for r in report["outcomes"]))

    def test_idempotent_review_and_minimal_audit(self):
        first = self.work.prepare(self.lid)
        self.assertEqual(first, self.work.prepare(self.lid))
        rows = self.db.execute("SELECT * FROM audit_v1").fetchall()
        self.assertEqual(len(rows), 2)
        for field in ["name", "phone", "source"]:
            self.assertNotIn(self.rows[0]["lead"][field], str(rows))
        self.assertNotIn("draft", self._after_reply())

    def _after_reply(self):
        self.work.receive(self.lid, "request", "Can I see a demo?")
        return self.work.prepare(self.lid)

    def test_milestone_order_and_replay(self):
        refs = dict.fromkeys(crm.FLOW[0][2], "sample")
        with self.assertRaises(ValueError):
            self.work.advance(self.lid, "start", 0, refs)
        self._after_reply()
        self.work.advance(self.lid, "start", 0, refs)
        self.assertTrue(self.work.advance(self.lid, "start", 0, refs)["replay"])
        for stage in [True, 2, 7, 8]:
            with self.assertRaises(ValueError):
                self.work.advance(self.lid, "bad", stage, {})
        with self.assertRaises(ValueError):
            self.work.advance(self.lid, "start", 0, dict(refs, need="changed"))
        crm.advance(self.db, self.lid, "lost", crm.LOST, {"loss_reason":"declined"})
        with self.assertRaises(ValueError):
            self.work.prepare(self.lid)

    def test_cannot_skip_audited_milestone(self):
        self._after_reply()
        crm.advance(self.db, self.lid, "outside", 0, dict.fromkeys(crm.FLOW[0][2], "sample"))
        with self.assertRaisesRegex(ValueError, "missing audited milestone"):
            self.work.advance(self.lid, "outside", 0, dict.fromkeys(crm.FLOW[0][2], "sample"))
        with self.assertRaisesRegex(ValueError, "missing audited milestone"):
            self.work.advance(self.lid, "next", 1, dict.fromkeys(crm.FLOW[1][2], "sample"))

    def test_expired_source_still_accepts_refusal(self):
        self.work.day = "2027-02-02"
        with self.assertRaises(ValueError):
            self.work.prepare(self.lid)
        self.assertEqual(self.work.receive(self.lid, "last", "Stop")["state"], "suppressed")
        self.work.day = "2026-12-29"
        with self.assertRaises(ValueError):
            self.work.prepare(self.lid)

    def test_missing_or_edited_history_stops_factory_before_onboarding(self):
        args = arch.exercise(self.work, self.rows[0])[:4]
        for sql in (
            "DELETE FROM audit_v1 WHERE step='stage-3'",
            "UPDATE audit_v1 SET role='00' WHERE step='stage-6'",
            "UPDATE audit_v1 SET result_ref='wrong' WHERE step='stage-2'",
            "UPDATE audit_v1 SET ref='wrong' WHERE step='stage-0'",
            "UPDATE audit_v1 SET day='2026-12-28' WHERE step='stage-1'",
            "DELETE FROM audit_v1 WHERE step='quote_ref'",
            "UPDATE audit_v1 SET ref='wrong' WHERE step='quote_ref'",
            "UPDATE journal SET digest='wrong' WHERE kind='stage'",
            "UPDATE journal SET result='{}' WHERE kind='stage'",
            "DELETE FROM journal WHERE kind='stage'",
        ):
            with self.subTest(sql=sql):
                self.db.execute("SAVEPOINT corrupt")
                try:
                    self.assertGreater(self.db.execute(sql).rowcount, 0)
                    with patch.object(self.work.team, "dispatch") as dispatch, self.assertRaises(ValueError):
                        self.work.factory(*args)
                    dispatch.assert_not_called()
                finally:
                    self.db.execute("ROLLBACK TO corrupt")
                    self.db.execute("RELEASE corrupt")

    def test_changed_current_terms_cannot_replace_audited_quote(self):
        lid, quote, receipt, profile, _ = arch.exercise(self.work, self.rows[0])
        revised = arch.fulfillment.quote(lid, dict(quote["terms"], setup_cents=12300))
        with self.db:
            self.db.execute("UPDATE opportunity SET quote_ref=? WHERE lead=?", (revised["ref"], lid))
        with patch.object(self.work.team, "dispatch") as call, self.assertRaisesRegex(ValueError, "audited terms"):
            self.work.factory(lid, revised, receipt, profile)
        call.assert_not_called()

    def test_audited_history_survives_next_day_and_replay(self):
        self._after_reply()
        refs = dict.fromkeys(crm.FLOW[0][2], "sample")
        self.work.advance(self.lid, "start", 0, refs)
        self.work.day = "2026-12-30"
        self.assertTrue(self.work.advance(self.lid, "start", 0, refs)["replay"])
        result = self.work.advance(self.lid, "next", 1, dict.fromkeys(crm.FLOW[1][2], "sample"))
        self.assertEqual(result["stage"], crm.FLOW[1][0])
        self.assertEqual(self.db.execute("SELECT count(*) FROM journal WHERE kind='stage'").fetchone()[0], 2)

    def test_edited_research_held(self):
        self.rows[0]["verification"]["domain"] = "wrong.example"
        with self.db:
            self.db.execute("UPDATE leads SET report=? WHERE id=?", (json.dumps(self.rows[0]),self.lid))
        with self.assertRaises(ValueError):
            self.work.prepare(self.lid)

    def test_private_queue_read_only(self):
        lead = self.rows[0]["lead"]
        pipeline.prepare(self.db, self.lid, dict(email="office@citrus.example", source=lead["source"],
                         verified_on=self.work.day, hook="Your site lists AC repair.",
                         subject="Service calls", question="How do you handle calls?"), self.work.day)
        with TemporaryDirectory() as folder:
            path = Path(folder) / "source.sqlite"
            db = sqlite3.connect(path)
            self.db.backup(db)
            db.close()
            before = path.read_bytes()
            self.assertEqual(len(arch.walkthroughs(path, self.work.day)["scenarios"]), 1)
            self.assertEqual(arch.walkthroughs(path, "2026-12-30")["scenarios"], [])
            self.assertEqual(before, path.read_bytes())

    def test_cross_tenant_or_modified_receipt(self):
        lid,q,r,p,s = arch.exercise(self.work, self.rows[0])
        for key, value in [("amount_cents", 1), ("owner_signoff", False), ("source","stripe")]:
            with self.assertRaises(ValueError):
                self.work.account(lid,q,{**r,key:value},p,s)
        with self.assertRaises(ValueError):
            self.work.account(lid,q,r,dict(p, business="Unrelated"),s)
        with self.assertRaises(ValueError):
            self.work.account(lid,q,r,p,[s[0],dict(s[1],tenant_id="other")])

    def test_failed_or_incomplete_qa_stops_reporting(self):
        args = arch.exercise(self.work, self.rows[0])
        for checks in [{}, dict.fromkeys(oversight.CRITICAL, False), {"ok": True}]:
            with patch("quality.evaluate",return_value=dict(passed=True,checks=checks,external_actions=[])), \
                    patch("success.assess") as analyze, self.assertRaises(ValueError):
                self.work.account(*args)
            analyze.assert_not_called()
        self.assertEqual(self.db.execute("SELECT DISTINCT step FROM audit_v1 WHERE role='12'").fetchall(),
                         [("hold",)])

    def test_forbidden_capabilities_even_nested(self):
        for bad in [{"external_actions":["send"]}, {"tool_ids":["transfer"]}, {"booked":True},
                    {"dispatch_enabled":1}, {"payment_verified":True}, {"collected_cents":1}]:
            with self.assertRaises(ValueError):
                oversight.offline({"nested":[bad]})
