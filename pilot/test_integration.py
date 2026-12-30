from copy import deepcopy
import sqlite3
import unittest
import crm
import integration as it
from sales import fingerprint


class Connections(unittest.TestCase):
    def setUp(self):
        self.baseline = {"results":[dict(crm.schema(),id="default")]}
        for n,s in enumerate(self.baseline["results"][0]["stages"]):
            s["id"] = str(n)
        self.approved = [dict(id="123",url="https://app.hubspot.com/contacts/15/record/0-2/123",
                              name="Sample",domain="sample.example")]
        self.live = dict(accountId=15,companies=[dict(id=123,archived=False,url=self.approved[0]["url"],
                         properties=dict(name="Sample", domain="sample.example"))],
                         properties=[dict(name="pipeline",options=[dict(value="default",label=crm.NAME)]),
                                     dict(name="dealstage",options=[dict(value=str(n),label=row[0])
                                                                   for n,row in enumerate(crm.FLOW)])])
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.data = dict(batch="b",day="2026-12-29",stageCount=9,taskCount=6,times=[],
                         rows=[dict(self.approved[0],ref="r",lead="abc0123456789abc")])
        self.at = "2026-12-29T16:00:00Z"
        self.decision = dict(reviewRef="r",section="Email",choice="Hold",business="Sample",
                             hubspot="123",note="",at=self.at)
        self.report = dict(batch="b",snapshot=self.data["day"],authorization=False,decisions=[self.decision])
        it.record(self.db,self.data)

    def ingest(self):
        return it.import_reviews(self.db,self.data,self.report,self.at)

    def test_mapping(self):
        self.assertFalse(it.hubspot(self.live,self.approved,self.baseline)["write_enabled"])
        for field,bad in (("accountId",100),("companies",[]),("companies",self.live["companies"]*2)):
            self.assertRaises(ValueError,it.hubspot,dict(self.live,**{field:bad}),self.approved,self.baseline)

    def test_stage_and_company_drift(self):
        for key in ("id","archived","domain","stage"):
            live = deepcopy(self.live)
            item = live["companies"][0]
            if key=="stage": live["properties"][1]["options"][1]["value"]="different"
            elif key=="domain": item["properties"]["domain"]="other.example"
            else: item[key]=True
            self.assertRaises(ValueError,it.hubspot,live,self.approved,self.baseline)

    def test_replay_never_approves(self):
        self.assertEqual(self.ingest(),dict(inserted=1,replay=0,authorization=False,external_actions=[]))
        self.assertEqual(self.ingest()["replay"],1)
        self.decision["choice"]="Reviewed"
        self.assertRaises(ValueError,self.ingest)

    def test_no_partial_import(self):
        self.report["decisions"].append(dict(self.decision,section="Appointment",time=self.at))
        self.assertRaises(ValueError,self.ingest)
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM decisions_v1").fetchone()[0],0)

    def test_conflicting_input_rejected(self):
        for key,value in (("batch","else"),("authorization",True),("snapshot","2026-12-28")):
            self.assertRaises(ValueError,it.import_reviews,self.db,self.data,
                              dict(self.report,**{key:value}),self.at)
        for key,value in (("choice","Send"),("reviewRef","x"),("business","other"),("hubspot","987"),
                          ("at","2026-12-30T20:00:00Z"),("section","Send")):
            self.assertRaises(ValueError,it.import_reviews,self.db,self.data,
                              dict(self.report,decisions=[dict(self.decision,**{key:value})]),self.at)
