import unittest
import json
from copy import deepcopy
import crm, fulfillment, team, sales
from test_sales import example, DAY
from pipeline import prepare, hold, reply
from engagement import campaign

def schema():
    p=crm.schema()
    p["id"]="new"
    for n,stage in enumerate(p["stages"]): stage["id"]=str(n+11)
    return {"pipelineResults":{"objectType":"DEAL","results":[p]}}

class SalesFlow(unittest.TestCase):
    def setUp(self):
        self.db=sales.open_store(":memory:")
        self.addCleanup(self.db.close)
        self.team=team.Team(self.db)
        self.lid=sales.run(self.db,[example()],DAY)["reports"][0]["id"]
        self.contact=dict(email="office@air.example",source=example()["source"],verified_on=DAY,
                          subject="Coverage",hook="Your site lists service.",question="How are calls routed?")
        prepare(self.db,self.lid,self.contact,DAY)

    def move(self,stage,key=None,q=None):
        refs={k:"proof-"+k for k in crm.FLOW[stage][2]}
        if q: refs["approved_quote"]=q
        return crm.advance(self.db,self.lid,key or "evt-"+str(stage),stage,refs)

    def test_binding(self):
        raw=schema()
        self.assertEqual(crm.binding(raw),("new",[str(i+11) for i in range(9)]))
        for field,value in [("label","other"),("id","12"),("displayOrder",2),("metadata",{"probability":"0.99"})]:
            bad=deepcopy(raw)
            bad["pipelineResults"]["results"][0]["stages"][0][field]=value
            with self.assertRaises(ValueError): crm.binding(bad)
        raw["pipelineResults"]["results"]*=2
        with self.assertRaises(ValueError): crm.binding(raw)

    def test_no_deal_from_draft(self):
        with self.assertRaises(ValueError): crm.preview(self.db,self.lid,schema())
        with self.assertRaises(ValueError): self.move(1)
        with self.assertRaises(ValueError): self.move(8)
        with self.assertRaises(ValueError): crm.advance(self.db,self.lid,"evt",0,{})
        self.assertEqual(len(campaign(self.db,DAY)),1)
        self.assertEqual(self.team.review(DAY)["opportunities"],{})

    def test_event_replay_and_preview(self):
        self.move(0)
        self.assertTrue(self.move(0)["replay"])
        with self.assertRaises(ValueError): self.move(1,key="evt-0")
        preview=crm.preview(self.db,self.lid,schema())
        self.assertEqual(preview["properties"]["dealstage"],"11")
        self.assertFalse(preview["write_enabled"])
        self.assertNotIn("amount",preview["properties"])
        self.assertEqual(campaign(self.db,DAY),[])
        self.assertEqual(self.db.execute("select count(*) from journal").fetchone()[0],1)

    def test_suppress(self):
        self.move(0)
        x=self.team.receive(self.lid,"ref-001","Please take us off the list, even for a demo")
        self.assertEqual(x["state"],"suppressed")
        self.assertEqual(self.db.execute("select count(*) from suppressed").fetchone()[0],4)
        self.assertEqual(self.team.receive(self.lid,"ref-002","interested")["state"],"suppressed")
        with self.assertRaises(ValueError): self.move(1)
        with self.assertRaises(ValueError): crm.preview(self.db,self.lid,schema())
        self.move(8)
        self.assertEqual(self.team.review(DAY)["opportunities"],{"Closed lost":1})

    def test_intent(self):
        with self.assertRaises(ValueError): self.team.appointments(self.lid,DAY+"T08:00-05:00",[])
        body="Please show me a demo of overflow"
        for i in range(2): self.team.receive(self.lid,"inbound-1",body)
        row=self.db.execute("SELECT result FROM journal").fetchall()
        self.assertEqual(len(row),1)
        self.assertNotIn(body,row[0][0])
        self.assertFalse(self.team.appointments(self.lid,DAY+"T08:00-05:00",[])["booked"])
        self.team.receive(self.lid,"price-1","What is the price?")
        with self.assertRaises(ValueError): self.team.appointments(self.lid,DAY+"T08:00-05:00",[])

    def test_proposal_and_gate(self):
        terms=fulfillment.example()[1]
        with self.assertRaises(ValueError): self.team.proposal(self.lid,terms)
        for i in range(4): self.move(i)
        q=self.team.proposal(self.lid,terms)
        q2=self.team.proposal(self.lid,dict(terms,setup_cents=12000))
        with self.assertRaises(ValueError): self.move(4,q=q["ref"])
        self.move(4,q=q2["ref"])
        with self.assertRaises(ValueError): self.move(5,q=q["ref"])
        self.move(5,q=q2["ref"])
        self.move(6,q=q2["ref"])
        with self.assertRaises(ValueError): self.move(7,q=q2["ref"])
        with self.assertRaises(ValueError): self.team.onboard(self.lid,q,{},{})
        self.assertEqual(self.team.review(DAY)["opportunities"],{"Payment pending":1})

    def test_holds(self):
        hold(self.db,self.lid)
        self.assertEqual(self.team.receive(self.lid,"id-1","interested")["state"],"hold")
        with self.assertRaises(ValueError): self.move(0)
        self.assertEqual(reply(self.db,self.lid,"please delete my details",DAY)["status"],"suppressed")

    def test_errors(self):
        for _ in range(2):
            with self.assertRaises(TypeError): self.team.dispatch({"role":"closing","args":{}})
        self.assertEqual(self.team.review(DAY)["unresolved"],1)
        for role in ("send","invoice","deploy","book","delete","exec","charge"):
            with self.assertRaises(ValueError): self.team.dispatch({"role":role,"args":{}})

    def test_all_roles(self):
        result=team.rehearsal()
        self.assertEqual(result["onboarding"],"qa_only")
        self.assertEqual(result["after"]["opportunities"],{"Payment pending":1})
        self.assertFalse(result["live"] or result["payment_verified"] or result["appointment"]["booked"])
        self.assertEqual(result["after"]["campaign"],[])
        self.assertEqual(result["after"]["allowed_external_actions"],[])

    def test_stop_overrides_collision_and_replay(self):
        self.team.receive(self.lid,"key","demo")
        with self.assertRaises(ValueError): self.team.receive(self.lid,"key","stop")
        self.assertEqual(self.team.receive(self.lid,"key","demo")["state"],"suppressed")
        self.assertEqual(campaign(self.db,DAY),[])

    def test_stop_on_damaged_copy(self):
        with self.db: self.db.execute("UPDATE proposals SET content='{}'")
        self.assertEqual(self.team.receive(self.lid,"block","stop")["state"],"suppressed")
        self.assertEqual(self.team.review(DAY)["unresolved"],1)

    def test_decline_after_demo(self):
        self.team.receive(self.lid,"key","demo")
        self.move(0)
        self.move(8)
        with self.assertRaises(ValueError): self.team.appointments(self.lid,DAY+"T08:00-05:00",[])

    def test_refuse_outer_transaction(self):
        self.db.execute("insert into suppressed values('test')")
        with self.assertRaises(ValueError): self.move(0)
        self.assertTrue(self.db.in_transaction)
        self.assertEqual(self.db.execute("select count(*) from suppressed").fetchone()[0],1)

    def test_reject_archived_and_changed(self):
        raw=schema()
        raw["pipelineResults"]["results"][0]["archived"]=True
        with self.assertRaises(ValueError): crm.binding(raw)
        with self.db: self.db.execute("update leads set report=replace(report,'Fictional Air','Other')")
        with self.assertRaises(ValueError): self.move(0)

    def test_email_only_suppression(self):
        with self.db: self.db.execute("insert into suppressed values('office@air.example')")
        with self.assertRaises(ValueError): self.team.receive(self.lid,"key","demo")
