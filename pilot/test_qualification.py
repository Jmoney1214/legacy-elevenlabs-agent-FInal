import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest

import architecture
import engagement
import pipeline
import sales
import qualification as q

DAY = "2026-12-29"


class Screening(unittest.TestCase):
    def setUp(self):
        self.db = sales.open_store(":memory:")
        self.addCleanup(self.db.close)
        self.work = architecture.Workbench(self.db, DAY)
        self.rows = architecture.synthetic_batch(self.work)
        self.lid = self.rows[0]["id"]
        self.lead = self.rows[0]["lead"]
        self.contact = dict(email="office@example.test",source=self.lead["source"],verified_on=DAY,
                            hook="A service question.",question="How do you route calls?",subject="Calls")
        self.draft = pipeline.prepare(self.db,self.lid,self.contact,DAY)
        self.approved = [dict(name=self.lead["name"],id="123",domain=sales.host_key(self.lead["source"]))]
        self.reviews = []
        for row in self.rows:
            lead = row["lead"]
            inbox = self.contact["email"] if row["id"]==self.lid else None
            self.reviews.append(dict(id=row["id"],source=lead["source"],identity=True,phone=True,
                            service=True,after_hours=True,call_cta=True,email=True if inbox else None,
                            note="Confirmed in fixture",extra_sources=[],coverage="unspecified",
                            checked=DAY,binding=q.bind(lead,inbox)))

    def run_screen(self, **options):
        return q.cohort(self.db,self.reviews,self.approved,DAY,**options)

    def signal(self,key="intake_problems"):
        return dict(lead_id=self.lid,signal=key,kind=q.SIGNALS[key],reference="ref-"+key,
                    recorded_by="research",reviewed_by="operator",observed=DAY,reviewed=DAY,
                    confirmed=True,binding=self.reviews[0]["binding"])

    def test_points_and_caps(self):
        a = self.run_screen()
        self.assertEqual(a["counts"], {"research":3,"copy_review":1})
        self.assertEqual(a["rows"][0]["score"],65)
        self.assertTrue(all(not row["send_allowed"] for row in a["rows"]))
        b = self.run_screen(signals=[self.signal()])["rows"][0]
        self.assertEqual((b["score"],b["grade"],b["action"]), (80,"A","budget_hold"))
        c = self.run_screen(signals=[self.signal(k) for k in q.SIGNALS],demo_budget=[self.lid])["rows"][0]
        self.assertEqual((c["score"],c["action"],c["unknown"]), (100,"demo_review",[]))
        self.reviews[0]["after_hours"]=False
        self.assertEqual(self.run_screen()["rows"][0]["action"],"research")
        self.reviews[0]["call_cta"]=False
        self.assertEqual(self.run_screen()["rows"][0]["action"],"reject")

    def test_unsupported_proofs(self):
        for key,value in [("confirmed",1),("binding","broken"),("observed","2026-10-01"),
                          ("kind","public_listing"),("reviewed_by","Research"),("lead_id","unknown"),
                          ("observed","2026-12-30")]:
            with self.assertRaises(ValueError):
                self.run_screen(signals=[dict(self.signal(),**{key:value})])
        self.assertRaises(ValueError,self.run_screen,signals=[self.signal()]*2)

    def test_scope(self):
        for key,value in [("checked","2026-12-28"),("identity",1),("email",None),
                          ("extra_sources",["https://other.test"]),("binding","bad")]:
            with self.assertRaises(ValueError):
                q.assess(self.lead,dict(self.reviews[0],**{key:value}),DAY,self.contact["email"])
        self.reviews.pop()
        self.assertRaises(ValueError,self.run_screen)

    def test_number_dispute_and_inbox(self):
        for k in ("phone","identity","service","email"):
            self.reviews[0][k]=False
            self.assertEqual(self.run_screen()["rows"][0]["action"],"hold")
            self.reviews[0][k]=True

    def test_refusal_always_wins(self):
        q.persist(self.db,self.run_screen())
        self.assertEqual(len(engagement.campaign(self.db,DAY)),1)
        self.assertEqual(self.work.receive(self.lid,"stop-event","Stop")["state"],"suppressed")
        self.assertFalse(engagement.campaign(self.db,DAY))
        self.assertRaises(ValueError,self.work.prepare,self.lid)

    def test_duplicate_and_refusal_in_screen(self):
        with self.db:
            self.db.execute("INSERT INTO suppressed VALUES(?)",(sales.identities(self.lead)[1],))
        self.assertIn("suppressed",self.run_screen()["rows"][0]["holds"])
        with self.db:
            domain=sales.identities(self.lead)[0]
            entry=json.loads(self.db.execute("SELECT facts FROM discovery_queue WHERE domain=?",(domain,)).fetchone()[0])
            entry["phone"]="4075550198"
            self.db.execute("UPDATE discovery_queue SET facts=? WHERE domain=?",(json.dumps(entry),domain))
        self.assertRaises(ValueError,self.run_screen)

    def test_review_does_not_advance_sales(self):
        q.persist(self.db,self.run_screen())
        pipeline.decide(self.db,self.draft["ref"],"copy_reviewed",DAY)
        self.assertFalse(engagement.campaign(self.db,DAY)[0]["send_allowed"])
        self.assertEqual(self.db.execute("SELECT count(*) FROM opportunity").fetchone()[0],0)
        self.assertRaises(ValueError,q.guard,self.db,self.lid,self.lead,DAY,None,"edited")
        self.db.execute("UPDATE proposals SET state='superseded'")
        self.assertRaises(ValueError,q.guard,self.db,self.lid,self.lead,DAY)

    def test_immutability(self):
        q.persist(self.db,self.run_screen())
        for change in (dict(subject="Different"),dict(email="new@example.test")):
            self.assertRaises(ValueError,pipeline.prepare,self.db,self.lid,dict(self.contact,**change),DAY)
        self.assertFalse(engagement.campaign(self.db,"2026-12-30"))
        self.db.execute("UPDATE qualification_v1 SET digest='x'")
        self.assertFalse(engagement.campaign(self.db,DAY))

    def test_make_copy_and_rescreen(self):
        with TemporaryDirectory() as d:
            source,first,last=[Path(d)/name for name in ("source","first","last")]
            with sqlite3.connect(source) as db:
                self.db.backup(db)
            db.close()
            before = source.read_bytes()
            data = dict(reviews=self.reviews,approved=self.approved)
            q.make_copy(source,first,data,DAY)
            self.assertRaises(ValueError,q.make_copy,source,first,data,DAY)
            self.assertEqual(q.make_copy(first,last,data,DAY)["counts"]["copy_review"],1)
            self.assertEqual(before,source.read_bytes())
