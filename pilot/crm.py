"""Strict HubSpot read adapter and local opportunity ledger. No remote writes."""
from decimal import Decimal
import json
from contextlib import contextmanager
import re
from sales import blocked, fingerprint, identities

NAME = "Riley AI Receptionist"
# stage label, provisional percent, evidence references required to enter, next action
FLOW = (
    ("Qualified opportunity",10,("interest","need","owner_review"),"Ask about intake and call volume"),
    ("Discovery complete",20,("service_area","call_flow","decision_path","volume"),"Review the walkthrough"),
    ("Demo scheduled",30,("agreement","calendar_record"),"Verify attendance"),
    ("Demo held",45,("attendance","notes"),"Review scope, usage and costs"),
    ("Proposal delivered",60,("approved_quote","delivery"),"Await written acceptance"),
    ("Terms accepted",80,("approved_quote","acceptance"),"Review payment request"),
    ("Payment pending",90,("approved_quote","request_record"),"Reconcile provider evidence"),
    ("Closed won",100,("approved_quote","verified_settlement"),"Hold for onboarding approval"),
    ("Closed lost",0,("loss_reason",),"Close outreach and check suppression"),
)
WON, LOST = 7,8

def schema():
    return {"label":NAME,"displayOrder":1,"stages":[
        {"displayOrder":i,"label":name,"metadata":{"probability":str(pct/100)}}
        for i,(name,pct,_,_) in enumerate(FLOW)]}

def binding(snapshot):
    """Only accept a unique exact approved schema. No default-pipeline fallback."""
    raw=snapshot.get("pipelineResults",snapshot)
    if raw.get("objectType","DEAL") not in ("DEAL","0-3","deals"):
        raise ValueError("wrong object type")
    rows=[r for r in raw["results"] if r["label"]==NAME and not r.get("archived")]
    if len(rows)!=1 or not rows[0].get("id"): raise ValueError("missing or ambiguous Riley pipeline")
    row=rows[0]
    stages=sorted(row["stages"],key=lambda r:r["displayOrder"])
    if len(stages)!=len(FLOW) or len({r["displayOrder"] for r in stages})!=len(FLOW):
        raise ValueError("stage order changed")
    ids=[]
    for stage,(name,pct,_,_) in zip(stages,FLOW,strict=True):
        if stage.get("archived") or stage["label"]!=name or not stage.get("id") or Decimal(stage["metadata"]["probability"])!=Decimal(pct)/100:
            raise ValueError("stage configuration changed")
        ids.append(str(stage["id"]))
    if len(set(ids))!=len(FLOW): raise ValueError("duplicate stage IDs")
    return str(row["id"]),ids

def install(db):
    db.executescript("""
    CREATE TABLE IF NOT EXISTS proposals_ready(lead TEXT,ref TEXT,PRIMARY KEY(lead,ref));
    CREATE TABLE IF NOT EXISTS opportunity(
      lead TEXT PRIMARY KEY REFERENCES leads(id), stage INTEGER NOT NULL, quote_ref TEXT);
    CREATE TABLE IF NOT EXISTS journal(
      seq INTEGER PRIMARY KEY, event TEXT UNIQUE NOT NULL, lead TEXT NOT NULL,
      kind TEXT NOT NULL, digest TEXT NOT NULL, result TEXT NOT NULL, created TEXT DEFAULT CURRENT_TIMESTAMP);
    CREATE TABLE IF NOT EXISTS exceptions(
      key TEXT PRIMARY KEY, role TEXT NOT NULL, reason TEXT NOT NULL, created TEXT DEFAULT CURRENT_TIMESTAMP);
    """)

@contextmanager
def local_transaction(db):
    if db.in_transaction:
        raise ValueError("finish the current transaction first")
    with db:
        db.execute("BEGIN IMMEDIATE")
        yield

def suppress(db,lid):
    """Commit refusal first. Corrupt proposals must not undo suppression."""
    with local_transaction(db):
        if not db.execute("UPDATE leads SET status='suppressed' WHERE id=?",(lid,)).rowcount:
            raise ValueError("unknown lead")
        db.execute("UPDATE proposals SET state='suppressed' WHERE lead_id=?",(lid,))
        rows=db.execute("SELECT content FROM proposals WHERE lead_id=?",(lid,)).fetchall()
        values=set()
        damaged=False
        try:
            values.update(identities(read_lead(db,lid)[0]))
        except (KeyError,TypeError,ValueError,AttributeError):
            damaged=True
        for raw, in rows:
            try:
                values.add(json.loads(raw)["to"].strip().lower())
            except (KeyError,TypeError,ValueError,AttributeError):
                damaged=True
        db.executemany("INSERT OR IGNORE INTO suppressed VALUES (?)",[(x,) for x in values])
        if damaged:
            db.execute("INSERT OR IGNORE INTO exceptions(key,role,reason) VALUES(?,?,?)",
                       (fingerprint([lid,"corrupt"]),"reply","Check damaged contact manually"))

def event(db,lead,key,kind,payload,work):
    """Compact idempotent receipts. Payloads and raw reply text stay out of the journal."""
    if not isinstance(key,str) or not re.fullmatch(r"[a-zA-Z0-9_-]{3,96}",key): raise ValueError("bad event ID")
    digest=fingerprint([lead,kind,payload])
    with local_transaction(db):
        prior=db.execute("SELECT digest,result FROM journal WHERE event=?",(key,)).fetchone()
        if prior:
            if prior[0]!=digest: raise ValueError("event collision")
            return {**json.loads(prior[1]),"replay":True}
        result=work()
        db.execute("INSERT INTO journal(event,lead,kind,digest,result) VALUES (?,?,?,?,?)",
                   (key,lead,kind,digest,json.dumps(result)))
        return result

def read_lead(db,lid):
    row=db.execute("SELECT report,status FROM leads WHERE id=?",(lid,)).fetchone()
    if not row: raise ValueError("unknown lead")
    lead=json.loads(row[0])["lead"]
    if fingerprint(identities(lead)[0])[:16]!=lid: raise ValueError("lead mismatch")
    return lead,row[1]

def eligible(db,lid):
    lead,status=read_lead(db,lid)
    if lead["review"]["digest"]!=fingerprint({k:v for k,v in lead.items() if k!="review"}):
        raise ValueError("reverify lead")
    from qualification import guard
    from engagement import ET
    from datetime import datetime
    guard(db,lid,lead,datetime.now(ET).date().isoformat())
    if status in ("hold","suppressed") or blocked(db,lead): raise ValueError("lead blocked")
    for raw, in db.execute("SELECT content FROM proposals WHERE lead_id=?",(lid,)):
        if db.execute("SELECT 1 FROM suppressed WHERE lower(trim(identity))=?",
                      (json.loads(raw)["to"].strip().lower(),)).fetchone():
            raise ValueError("inbox blocked")
    return lead

def advance(db,lid,key,stage,refs):
    """Reviewed local records only. References are pointers, never payment evidence."""
    if type(stage) is not int or not 0<=stage<=LOST: raise ValueError("unknown stage")
    if stage==WON: raise ValueError("no verified payment adapter")
    name,_,needed,action=FLOW[stage]
    if type(refs)!=dict or set(refs)!=set(needed) or not all(
            isinstance(v,str) and re.fullmatch(r"[A-Za-z0-9_-]{3,96}",v) for v in refs.values()):
        raise ValueError("missing or unsafe evidence references")
    def move():
        if stage==LOST: read_lead(db,lid)
        else: eligible(db,lid)
        current=db.execute("SELECT stage,quote_ref FROM opportunity WHERE lead=?",(lid,)).fetchone()
        prev,quote=current or (-1,None)
        if prev in (WON,LOST) or (stage==LOST and prev==-1) or (stage!=LOST and stage!=prev+1):
            raise ValueError("out of order or closed")
        if stage==4:
            quote=refs["approved_quote"]
            if not re.fullmatch("[0-9a-f]{64}",quote): raise ValueError("quote reference required")
            if not db.execute("SELECT 1 FROM proposals_ready WHERE lead=? AND ref=?",(lid,quote)).fetchone():
                raise ValueError("unknown quote")
        elif stage in (5,6) and refs["approved_quote"]!=quote:
            raise ValueError("quote changed")
        db.execute("INSERT INTO opportunity VALUES (?,?,?) ON CONFLICT(lead) DO UPDATE SET stage=excluded.stage,quote_ref=excluded.quote_ref",(lid,stage,quote))
        db.execute("UPDATE leads SET status='opportunity' WHERE id=? AND status='draft_only'",(lid,))
        db.execute("UPDATE proposals SET state='superseded' WHERE lead_id=? AND state IN ('pending','copy_reviewed')",(lid,))
        return dict(stage=name,next=action,evidence=refs,external_actions=[])
    return event(db,lid,key,"stage",[stage,refs],move)

def preview(db,lid,snapshot):
    pipeline,ids=binding(snapshot)
    lead=eligible(db,lid)
    row=db.execute("SELECT stage FROM opportunity WHERE lead=?",(lid,)).fetchone()
    if not row: raise ValueError("research alone is not an opportunity")
    stage=row[0]
    fields={"pipeline":pipeline,"dealstage":ids[stage],"dealname":f"Riley | {lead['name']} | {lid}",
            "hs_next_step":FLOW[stage][3],"description":"Public source "+lead["source"]}
    return {"lead_id":lid,"properties":fields,"write_enabled":False,
            "requires":["recheck existing deals and associations","owner review of exact changes"]}
