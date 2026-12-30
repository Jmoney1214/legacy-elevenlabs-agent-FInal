from datetime import datetime, timedelta
import json
import unittest
from unittest.mock import patch

import architecture
import crm
import pipeline
import review_bridge as bridge
import sales
from test_availability import NOW, snapshot
from test_settlement import sample


class BridgeTests(unittest.TestCase):
    def setUp(self):
        self.db = sales.open_store(":memory:")
        self.addCleanup(self.db.close)
        self.work = architecture.Workbench(self.db, NOW[:10])
        self.report = architecture.synthetic_batch(self.work)[0]
        self.lid = self.report["id"]
        self.office = "office@citrus.example"
        pipeline.prepare(self.db,self.lid,dict(email=self.office, source=self.report["lead"]["source"],
            verified_on=NOW[:10], subject="Service calls", hook="Your site lists AC repair.",
            question="How do you handle calls?"), NOW[:10])

    def check_hold(self, result):
        self.assertEqual(result["status"], "hold")
        self.assertFalse(result["send_enabled"])
        self.assertTrue(result["slack_preview"])
        self.assertEqual(result["external_actions"], [])

    def test_gmail_quarantine_refusal_and_duplicate(self):
        msg = dict(id="private001",payload=dict(mime_type="text/plain",headers=[
            dict(name="From",value=self.office)],body=dict(content="Can we schedule a demo?")))
        def read():
            return bridge.mail(self.work,provider="gmail",mailbox="sales@demo.example",message=msg)
        self.check_hold(read())
        self.assertTrue(read()["replay"])
        self.assertEqual(crm.read_lead(self.db,self.lid)[1],"draft_only")
        msg["payload"]["body"]["content"] = "Unsubscribe"
        result = read()
        self.assertEqual(result["status"],"suppressed")
        self.assertTrue(read()["replay"])
        self.assertEqual(crm.read_lead(self.db,self.lid)[1],"suppressed")
        rows = self.db.execute("SELECT * FROM review_receipts_v1").fetchall()
        self.assertEqual(len(rows), 2)
        for secret in ("@", "private001", "Unsubscribe", "schedule", self.lid):
            self.assertNotIn(secret, json.dumps([result,rows]))

    def test_outlook_without_id_still_suppresses(self):
        msg = dict(from_recipient=dict(emailAddress=dict(address=self.office)),
                   body=dict(contentType="html",content="<p>Please stop</p>"))
        self.check_hold(bridge.mail(self.work,provider="outlook",mailbox="sales@demo.example",message=msg))
        self.assertEqual(crm.read_lead(self.db,self.lid)[1],"suppressed")

    def test_tentative_only_with_fresh_data_and_request(self):
        now = datetime.fromisoformat(NOW)
        def read():
            return bridge.times(self.work,lead_id=self.lid,snapshot=snapshot())
        with patch.object(bridge,"_now",return_value=now):
            self.check_hold(read())
            self.work.receive(self.lid,"inbound","Can I see a demo?")
            result = read()
            self.assertFalse(result["booked"])
            self.assertEqual(len(result["tentative"]),2)
            self.assertTrue(read()["replay"])
        with patch.object(bridge,"_now",return_value=now + timedelta(minutes=15)), \
                patch.object(self.work,"times") as propose:
            self.check_hold(read())
            propose.assert_not_called()

    def test_pending_match_replay_and_refund_no_stage_change(self):
        args = sample()
        with patch("settlement.review") as compare:
            self.check_hold(bridge.payment(self.work,**dict(args,lead_id=self.lid)))
            compare.assert_not_called()
        lid,quote,*_ = architecture.exercise(self.work,self.report)
        self.check_hold(bridge.payment(self.work,**dict(args,lead_id=lid)))
        args.update(lead_id=lid,quote=quote)
        for obj in [args["intent"],args["event"]["data"]["object"]]:
            obj["metadata"].update(lead_id=lid,tenant_id=quote["tenant_id"],quote_ref=quote["ref"])
        result = bridge.payment(self.work,**args)
        self.assertEqual(result["status"],"sandbox_match")
        self.assertFalse(result["payment_verified"] or result["deployment_enabled"])
        self.assertEqual(result["collected_cents"],0)
        self.assertTrue(bridge.payment(self.work,**args)["replay"])
        args["intent"]["latest_charge"]["refunded"] = True
        self.check_hold(bridge.payment(self.work,**args))
        self.assertEqual(self.db.execute("SELECT stage FROM opportunity WHERE lead=?", (lid,)).fetchone(),(6,))
        self.work.receive(self.lid,"opt-out","Stop")
        with patch("settlement.review") as compare:
            self.check_hold(bridge.payment(self.work,**args))
            compare.assert_not_called()

    def test_no_commit_of_unrelated_transaction(self):
        self.db.execute("BEGIN")
        result = bridge.mail(self.work,provider="gmail",mailbox="sales@demo.example",message={})
        self.check_hold(result)
        self.assertIsNone(result["receipt"])
        self.assertTrue(self.db.in_transaction)
