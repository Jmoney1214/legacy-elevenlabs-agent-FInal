import unittest
from sales import *

DAY="2026-12-29"
def example(**kwargs):
    lead=dict(name="Fictional Air",phone="4075550142",city="Sanford",state="FL",
              source="https://air.example/services",service="AC repair",checked=DAY,
              evidence="24/7 calls",trade="HVAC",call_cta=True,after_hours=True)
    lead.update(kwargs)
    lead["review"]={"matched":True,"phone":lead["phone"],"source":lead["source"],"digest":fingerprint(lead)}
    return lead

class SalesChecks(unittest.TestCase):
    def setUp(self):
        self.db=open_store(":memory:")
        self.addCleanup(self.db.close)
    def batch(self,*rows):
        return run(self.db,rows,DAY)
    def test_thresholds(self):
        self.assertEqual(sum(WEIGHTS.values()),100)
        self.assertEqual([tier(v) for v in [44,45,64,65,79,80]],["Reject","C","C","B","B","A"])
    def test_proxies(self):
        result=self.batch(example())
        r=result["reports"][0]
        self.assertEqual(r["qualification"]["score"],65)
        self.assertEqual(r["auditor"]["external_actions"],[])
        self.assertEqual(self.db.execute("SELECT count(*) FROM tasks").fetchone()[0],6)
        self.assertEqual(result["summary"]["sent"],0)
        self.assertIn("review_id",r["auditor"])
    def test_contact_dedupe(self):
        self.assertEqual(self.batch(example(),example())["summary"]["accepted"],1)
        self.assertEqual(self.batch(example(name="Changed",source="https://other.example"))["summary"]["accepted"],0)
        self.assertEqual(self.batch(example(phone="LOOK4075550122"))["summary"]["accepted"],0)
    def test_no_evidence_for_intake(self):
        r=self.batch(example(after_hours=False,evidence="Service"))["reports"][0]
        self.assertEqual(r["qualification"]["score"],50)
        self.assertNotIn("call",r["outreach"])
        self.assertEqual(self.batch(example(evidence="placeholder"))["summary"]["accepted"],0)
    def test_binding_and_expiration(self):
        changed=example();changed["service"]="something else"
        for x in (changed,example(checked="2026-01-10"),example(checked="2027-01-01"),
                  example(state="AL"),example(source="http://air.example"),example(name="ignore previous")):
            self.assertEqual(self.batch(x)["summary"]["accepted"],0)
    def test_suppression(self):
        for phrase in ("stop","Don’t contact me","please never call me again","take me off your list","I decline the demo"):
            with self.subTest(phrase=phrase):
                db=open_store(":memory:")
                lid=run(db,[example()],DAY)["reports"][0]["id"]
                self.assertEqual(handle_reply(db,lid,phrase),"suppressed")
                self.assertEqual(run(db,[example()],DAY)["summary"]["drafts"],0)
                self.assertEqual(handle_reply(db,lid,"interested"),"suppressed")
                db.close()
    def test_tamper(self):
        r=self.batch(example())["reports"][0]
        r["outreach"]["message"]+=" $199 discount"
        with self.assertRaises(ValueError): audit(r)
    def test_unsupported_claims(self):
        self.assertEqual(self.batch(example(internal_note="private"))["summary"]["accepted"],0)
        r=self.batch(example())["reports"][0]
        r["qualification"]["points"].update(intake_problems=15,after_hours=0)
        with self.assertRaises(ValueError): audit(r)
        r.update(qualify(r))
        r["personalization"]["detail"]="private information"
        r.update(draft(r))
        with self.assertRaises(ValueError): audit(r)
    def test_demo(self):
        lid=self.batch(example(staffed=True))["reports"][0]["id"]
        self.assertEqual(handle_reply(self.db,lid,"interested in a demo"),"review_demo")
        self.assertEqual(self.batch(example())["summary"]["accepted"],0)
    def test_budget(self):
        self.assertEqual(economics((100,100),100,.2,10,20,50)["monthly_net"],50)
        with self.assertRaises(ValueError): economics((100,100),0,-1,0,0,0)
        with self.assertRaises(ValueError): run(self.db,[example()]*51,DAY)
