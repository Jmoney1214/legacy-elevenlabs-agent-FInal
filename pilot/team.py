"""Local orchestrator. Runtime has no connectors, transport, secrets or release path."""
import argparse
from datetime import datetime
import json
from pathlib import Path
import crm, discovery, engagement, fulfillment, pipeline, sales

ROUTES={
    "opt_out":"Suppress every known channel", "negative":"Stop outreach",
    "auto_reply":"Hold and verify the inbox", "manual":"Read privately before proceeding",
    "demo":"Check intent, demo readiness and availability", "pricing":"Confirm scope and costs",
    "interested":"Confirm need and decision path", "objection":"Review existing coverage or concerns",
    "referral":"Verify role and permission before considering any new contact"
}

class Team:
    def __init__(self,db):
        self.db=db
        pipeline.init(db)
        crm.install(db)

    def review(self,today):
        drafts=engagement.campaign(self.db,today)
        pending=discovery.pending(self.db,today)
        return dict(date=today,search_briefs=discovery.briefs(today),
                    awaiting_verification=len(pending),campaign=drafts,
                    lead_states=dict(self.db.execute("SELECT status,count(*) FROM leads GROUP BY status")),
                    opportunities={crm.FLOW[k][0]:n for k,n in self.db.execute(
                        "SELECT stage,count(*) FROM opportunity GROUP BY stage")},
                    unresolved=self.db.execute("SELECT count(*) FROM exceptions").fetchone()[0],
                    allowed_external_actions=[],payments_verified=0)

    def receive(self,lid,key,text):
        label=engagement.classify(text)
        if label in ("opt_out","negative"):
            crm.suppress(self.db,lid)
        def work():
            lead,status=crm.read_lead(self.db,lid)
            if status=="suppressed" or sales.blocked(self.db,lead):
                state="suppressed"
            elif status=="hold": state="hold"
            else:
                crm.eligible(self.db,lid)
                state="review_demo" if label=="demo" else "manual_review"
            self.db.execute("UPDATE leads SET status=? WHERE id=?",(state,lid))
            self.db.execute("UPDATE proposals SET state=? WHERE lead_id=? AND state IN ('pending','copy_reviewed')",(state,lid))
            return dict(label=label,state=state,next="No further contact" if state=="suppressed" else
                        ("Maintain hold" if state=="hold" else ROUTES[label]),external_actions=[])
        result=crm.event(self.db,lid,key,"reply",text,work)
        if result.get("replay"):
            return dict(replay=True,state=crm.read_lead(self.db,lid)[1],next="No action on replay",external_actions=[])
        return result

    def appointments(self,lid,now,busy):
        crm.eligible(self.db,lid)
        if crm.read_lead(self.db,lid)[1]!="review_demo" or self.db.execute(
                "SELECT 1 FROM opportunity WHERE lead=? AND stage>=2",(lid,)).fetchone():
            raise ValueError("no open appointment request")
        last=self.db.execute("SELECT result FROM journal WHERE kind='reply' AND lead=? ORDER BY seq DESC LIMIT 1",(lid,)).fetchone()
        if not last or json.loads(last[0])["label"]!="demo": raise ValueError("no current demo request")
        return {"tentative":engagement.slots(now,busy),"booked":False,"requires":"Recheck all calendars, demo, owner and prospect."}

    def proposal(self,lid,terms):
        crm.eligible(self.db,lid)
        if not self.db.execute("SELECT 1 FROM opportunity WHERE lead=? AND stage=3",(lid,)).fetchone():
            raise ValueError("demo must be held")
        q=fulfillment.quote(lid,terms)
        with self.db:
            self.db.execute("DELETE FROM proposals_ready WHERE lead=?",(lid,))
            if q["status"]=="draft_only":
                self.db.execute("INSERT INTO proposals_ready VALUES (?,?)",(lid,q["ref"]))
        return q

    def onboard(self,lead_id,quote,receipt,profile):
        crm.eligible(self.db,lead_id)
        row=self.db.execute("SELECT stage,quote_ref FROM opportunity WHERE lead=?",(lead_id,)).fetchone()
        if not row or row[0]!=6 or row[1]!=quote.get("ref"):
            raise ValueError("Unmatched terms or missing payment request")
        return fulfillment.onboarding(lead_id,quote,receipt,profile)

    def dispatch(self,task):
        """One local task per JSON input. No general-purpose tool execution."""
        if self.db.in_transaction: raise ValueError("finish the current transaction first")
        role=task["role"]
        a=task["args"]
        operations={"lead":lambda:discovery.ingest(self.db,**a),
                    "crm":lambda:crm.advance(self.db,**a),
                    "hubspot_preview":lambda:crm.preview(self.db,**a),
                    "email":lambda:engagement.campaign(self.db,**a),
                    "reply":lambda:self.receive(**a),
                    "appointment":lambda:self.appointments(**a),
                    "closing":lambda:self.proposal(**a),
                    "onboarding":lambda:self.onboard(**a)}
        if role not in operations: raise ValueError("unknown role")
        try:
            return operations[role]()
        except (ValueError,TypeError,KeyError,AttributeError,OverflowError) as exc:
            with self.db:
                self.db.execute("INSERT OR IGNORE INTO exceptions(key,role,reason) VALUES(?,?,?)",
                                (sales.fingerprint(task),role,type(exc).__name__))
            raise

def rehearsal():
    """Run fictional review from public research through an isolated QA preview."""
    from test_sales import example, DAY
    from test_discovery import fixture
    db=sales.open_store(":memory:")
    try:
        t=Team(db)
        task=lambda role,**args:t.dispatch({"role":role,"args":args})
        intake=task("lead",records=[fixture()],today=DAY)
        facts=intake["queue"][0]
        lead=example(**facts)
        lid=sales.run(db,[lead],DAY)["reports"][0]["id"]
        contact=dict(email="office@fictional.example",source=lead["source"],verified_on=DAY,
                     subject="Service requests",hook="Your site mentions AC repair.",question="How do you handle overflow?")
        pipeline.prepare(db,lid,contact,DAY)
        drafts=task("email",today=DAY)
        result=task("reply",lid=lid,key="inbound-001",text="May I see a demo?")
        def move(i):
            refs={field:"fixture-"+field for field in crm.FLOW[i][2]}
            if i>=4: refs["approved_quote"]=q["ref"]
            return task("crm",lid=lid,key="stage-"+str(i),stage=i,refs=refs)
        move(0)
        move(1)
        times=task("appointment",lid=lid,now=DAY+"T08:00:00-05:00",busy=[])
        move(2)
        move(3)
        _,terms,_,profile=fulfillment.example()
        q=task("closing",lid=lid,terms=terms)
        for i in (4,5,6): move(i)
        profile["tenant_id"]=fulfillment.tenant_for(lid)
        receipt=dict(fulfillment.receipt_template(q,profile),amount_cents=q["setup_due_cents"],
                     fixture_settled=True,owner_signoff=True,customer_signoff=True)
        preview=task("onboarding",lead_id=lid,quote=q,receipt=receipt,profile=profile)
        return dict(fictional=True,drafts=len(drafts),label=result["label"],appointment=times,
                    closing=q["status"],onboarding=preview["status"],payment_verified=preview["payment_verified"],
                    live=preview["deployment_enabled"],after=t.review(DAY))
    finally:
        db.close()

if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("command",choices=("schema","rehearse","review","task","terms"))
    p.add_argument("--db",type=Path)
    p.add_argument("--input",type=Path)
    args=p.parse_args()
    if args.command=="schema": out=crm.schema()
    elif args.command=="terms": out=fulfillment.terms_template()
    elif args.command=="rehearse": out=rehearsal()
    else:
        if not args.db or not args.db.is_file(): p.error("supply your existing private database")
        team=Team(sales.open_store(args.db))
        if args.command=="review": out=team.review(datetime.now(engagement.ET).date().isoformat())
        else:
            if not args.input: p.error("supply --input with the private task JSON")
            out=team.dispatch(json.loads(args.input.read_text()))
    print(json.dumps(out,indent=2))
