import unittest
from test_sales import example,DAY
from sales import run,open_store
from pipeline import init,prepare,decide,reply,hold

class Review(unittest.TestCase):
    def setUp(self):
        self.db=open_store(":memory:");self.addCleanup(self.db.close);init(self.db)
        self.lid=run(self.db,[example()],DAY)["reports"][0]["id"]
        self.details=dict(email="office@air.example",source=example()["source"],verified_on=DAY,
                          subject="Coverage",hook="Your site lists service.",question="How do calls get routed?")
        self.ref=prepare(self.db,self.lid,self.details,DAY)["ref"]
    def test_no_send(self):
        self.assertRaises(ValueError,decide,self.db,self.ref,"send",DAY)
        self.assertEqual(decide(self.db,self.ref,"copy_reviewed",DAY),"copy_reviewed")
        self.assertRaises(ValueError,decide,self.db,self.ref,"copy_reviewed",DAY)
    def test_replayed_and_changed(self):
        self.assertEqual(prepare(self.db,self.lid,self.details,DAY)["ref"],self.ref)
        self.assertEqual(self.db.execute("select count(*) from history").fetchone()[0],1)
        prepare(self.db,self.lid,{**self.details,"subject":"Different"},DAY)
        self.assertRaises(ValueError,decide,self.db,self.ref,"copy_reviewed",DAY)
    def test_tamper_and_expiry(self):
        self.assertRaises(ValueError,decide,self.db,self.ref,"copy_reviewed","2026-12-30")
        self.db.execute("update proposals set content='{}'")
        self.assertRaises(ValueError,decide,self.db,self.ref,"copy_reviewed",DAY)
    def test_suppress_after_prepare(self):
        self.assertEqual(reply(self.db,self.lid,"never call again",DAY)["next"],"No follow-up")
        self.assertRaises(ValueError,decide,self.db,self.ref,"copy_reviewed",DAY)
        self.assertRaises(ValueError,prepare,self.db,self.lid,self.details,DAY)
    def test_escalate(self):
        self.assertEqual(reply(self.db,self.lid,"What is the setup fee?",DAY)["status"],"manual_review")
        self.assertRaises(ValueError,prepare,self.db,self.lid,self.details,DAY)

    def test_hold(self):
        self.assertEqual(hold(self.db,self.lid),"hold")
        self.assertRaises(ValueError,decide,self.db,self.ref,"copy_reviewed",DAY)
        self.assertRaises(ValueError,prepare,self.db,self.lid,self.details,DAY)
        self.assertEqual(run(self.db,[example()],DAY)["summary"]["accepted"],0)
    def test_shared_inbox(self):
        row=example(name="Second Air",phone="4075550198",source="https://other.example/")
        lid=run(self.db,[row],DAY)["reports"][0]["id"]
        self.assertRaises(ValueError,prepare,self.db,lid,{**self.details,"source":row["source"]},DAY)
