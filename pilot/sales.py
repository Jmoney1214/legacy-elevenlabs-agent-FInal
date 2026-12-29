"""Riley pilot. Local reviewed evidence in, private drafts out. No sending tools."""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sqlite3
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timezone
from pathlib import Path
from typing import TypedDict
from urllib.parse import urlsplit

from langgraph.graph import StateGraph, START, END

VERSION = "pilot-1"
WEIGHTS = dict(inbound_value=20, phone_dependence=20, after_hours=15, intake_problems=15,
               decision_access=10, purchasing_potential=10, product_fit=10)
TRADES = {"hvac":"cooling", "plumbing":"plumbing", "roofing":"roofing", "electrical":"electrical"}
# A graph role receives only the evidence and artifacts needed for its assignment.
ROLES = {
    "research":("Check the dated source and concrete service.", []),
    "verification":("Match business number and source to a second review.", []),
    "qualification":("Score only documented signals.", ["research","verification"]),
    "personalization":("Choose a service-specific intake question.", ["qualification"]),
    "outreach":("Write a human opener and a review-only message.", ["personalization"]),
    "auditor":("Check identity, evidence, claim scope and suppression.", ["outreach"])
}
def fingerprint(obj):
    return hashlib.sha256(json.dumps(obj, sort_keys=True, separators=(",",":")).encode()).hexdigest()

def phone_key(value):
    if not isinstance(value,str) or not re.fullmatch(r"\+?[0-9( ).-]{10,24}",value.strip()):
        raise ValueError("invalid number format")
    digits = re.sub(r"\D", "", str(value))
    if len(digits)==11 and digits.startswith("1"):
        digits=digits[1:]
    if not re.fullmatch(r"[2-9]\d\d[2-9]\d{6}",digits):
        raise ValueError("invalid business number")
    return "+1"+digits

def host_key(url):
    u=urlsplit(url)
    if any(c.isspace() for c in url) or u.scheme!="https" or not u.hostname or u.username or u.password or "." not in u.hostname:
        raise ValueError("require an official HTTPS source")
    return u.hostname.lower().removeprefix("www.")

def identities(row):
    return (host_key(row["source"]),phone_key(row["phone"]),
            re.sub("[^a-z0-9]","",row["name"].casefold()))

def tier(score):
    return "A" if score>=80 else "B" if score>=65 else "C" if score>=45 else "Reject"

def economics(package,minutes,per_minute,fixed_monthly,fulfillment,setup_cost):
    from decimal import Decimal as D
    values=[D(str(i)) for i in (*package,minutes,per_minute,fixed_monthly,fulfillment,setup_cost)]
    if any(not n.is_finite() or n<0 for n in values): raise ValueError("enter verified nonnegative inputs")
    upfront,monthly,mins,rate,base,labor,one_time=values
    net=monthly-mins*rate-base-labor
    return dict(setup_net=float(upfront-one_time),monthly_net=float(net.quantize(D(".01"))),
                break_even_minutes=int((monthly-base-labor)//rate) if rate and monthly>=base+labor else None)

class State(TypedDict,total=False):
    lead: dict
    today: str
    research: dict
    verification: dict
    qualification: dict
    personalization: dict
    outreach: dict
    auditor: dict

def research(s):
    r=s["lead"]
    allowed={"name","phone","city","state","source","second_source","service","evidence","after_hours",
             "call_cta","trade","checked","staffed","review"}
    if set(r)-allowed or set(r["review"])!={"phone","matched","source","digest"}: raise ValueError("unknown fields")
    if "second_source" in r and host_key(r["second_source"])!=host_key(r["source"]): raise ValueError("alternate domain")
    if any(type(r.get(k,False)) is not bool for k in ("staffed","call_cta","after_hours")): raise ValueError("bad signals")
    age=(date.fromisoformat(s["today"])-date.fromisoformat(r["checked"])).days
    if not 0<=age<=30: raise ValueError("stale or future evidence")
    if r["trade"].casefold() not in TRADES or r.get("state")!="FL": raise ValueError("outside launch scope")
    for field in ("name","service","city","evidence"):
        v=r[field]
        if not isinstance(v,str) or not v.strip() or len(v)>250 or re.search(r"[<>{}\r\n]|https?://|ignore previous",v,re.I):
            raise ValueError("unreviewable "+field)
    return {"research":{"summary":r["service"],"citations":[r["source"]],"as_of":r["checked"]}}

def verification(s):
    r=s["lead"]
    domain,number,_=identities(r)
    proof=r["review"]
    if not re.search(r"24[ /-]*(?:7|hour|hr)|around the clock|nights and weekends|any hour",r["evidence"],re.I) and r.get("after_hours"):
        raise ValueError("after-hours needs supporting text")
    if proof["source"]!=r["source"] or phone_key(proof["phone"])!=number or proof.get("matched") is not True:
        raise ValueError("hold for verification")
    if proof.get("digest")!=fingerprint({k:v for k,v in r.items() if k!="review"}):
        raise ValueError("review invalidated by a change")
    return {"verification":{"domain":domain,"number":number,"confidence":"public listing only"}}

def scorecard(r):
    # These four are screening proxies. Never infer failed intake, authority or available funds.
    return dict(inbound_value=20 if r.get("service") and r.get("trade","").lower() in TRADES else 0,
                phone_dependence=20 if r.get("call_cta") is True else 0,
                after_hours=15 if r.get("after_hours") is True else 0,
                intake_problems=0, decision_access=0, purchasing_potential=0, product_fit=10)
def qualify(s):
    points=scorecard(s["lead"])
    return {"qualification":{"points":points,"score":sum(points.values()),"grade":tier(sum(points.values())),
           "unknown":["actual missed calls","decision maker","budget","inbound revenue"]}}

ANGLES={
 "hvac":("an AC issue","whether the system has stopped cooling"),
 "plumbing":("a plumbing request","whether water is still running"),
 "electrical":("an electrical service request","which area needs service"),
 "roofing":("a roof inspection","whether the caller wants a repair or an estimate")
}
def angle(s):
    r=s["lead"]
    scenario,detail=ANGLES[r["trade"].lower()]
    return {"personalization":{"scenario":scenario,"detail":detail,"basis":r["service"]}}

def draft(s):
    r=s["lead"]; a=s["personalization"]
    if s["qualification"]["grade"] in ("C","Reject"):
        return {"outreach":{"status":"research","next":"Verify additional fit signals before drafting."}}
    call=f"Hi, this is Justin. Who handles incoming service calls at {r['name']}? I saw you offer {r['service']}. What happens when a second call comes in while your team is busy?"
    msg=(f"Hi {r['name']} team,\n\nI saw your site lists {r['service']}. If someone calls about {a['scenario']} while the office is busy, how do you collect the details? "
         f"I built Riley, an AI receptionist. I can show you a short example that asks for the service area, {a['detail']}, and permission to record a callback number. "
         "Would a two-minute walkthrough be useful?\n\nJustin")
    if r.get("staffed") is True:
        call=(f"Hi, this is Justin. I saw {r['name']} offers {r['service']} and live answering. "
              "Do calls ever stack up, or does the current team already have that covered?")
        msg=(f"Hi {r['name']} team,\n\nI noticed your site mentions live answering for callers and lists {r['service']}. "
             "Do you also have a way to collect a second request while your team is on a call? "
             "I built Riley, an AI receptionist. If overflow is worth exploring, may I show you a two-minute example?\n\nJustin")
    return {"outreach":{"status":"review","call":call,"message":msg,"next":"Review with the owner. No contact authorized."}}

def audit(s):
    r=s["lead"]; q=s["qualification"]; d=s["outreach"]
    values=q["points"]
    if set(values)!=set(WEIGHTS) or any(not 0<=v<=WEIGHTS[k] for k,v in values.items()):
        raise ValueError("bad scorecard")
    expected=30+20*(r.get("call_cta") is True)+15*(r.get("after_hours") is True)
    if values!={"inbound_value":20, "phone_dependence":20 if r["call_cta"] else 0,
                "after_hours":15 if r["after_hours"] else 0,"product_fit":10,
                "intake_problems":0,"decision_access":0,"purchasing_potential":0}:
        raise ValueError("unsupported evidence weight")
    if s["personalization"]!=angle(s)["personalization"]: raise ValueError("unsupported intake question")
    if q["score"]!=expected or q["score"]!=sum(values.values()) or q["grade"]!=tier(expected):
        raise ValueError("score disagrees with evidence")
    if r["source"] not in s["research"]["citations"] or s["verification"]["number"]!=phone_key(r["phone"]):
        raise ValueError("source mismatch")
    if d["status"]=="review":
        if expected<65: raise ValueError("unqualified")
        for k in ("message","call"):
            if (r["name"] not in d[k] or r["service"] not in d[k] or
                re.search(r"\$|guarantee|you (?:lose|miss)|we saved|discount|free trial|%|https?://",d[k],re.I)):
                raise ValueError("unsupported claim")
        if d != draft(s)["outreach"]: raise ValueError("unapproved copy change")
    elif expected>=65: raise ValueError("unexpected hold")
    return {"auditor":{"status":"draft_only","cost_usd":0,"external_actions":[],
        "review_id":fingerprint([VERSION,r,q,d]),"approval_required":True}}

def build_team():
    graph=StateGraph(State)
    for k,fn in zip(ROLES,(research,verification,qualify,angle,draft,audit),strict=True):
        graph.add_node(k,fn)
        deps=ROLES[k][1]
        graph.add_edge(deps or START,k)
    graph.add_edge("auditor",END)
    return graph.compile()

def open_store(path):
    db=sqlite3.connect(path)
    db.executescript("""
    CREATE TABLE IF NOT EXISTS leads(id TEXT PRIMARY KEY, report TEXT, status TEXT);
    CREATE TABLE IF NOT EXISTS suppressed(identity TEXT PRIMARY KEY);
    CREATE TABLE IF NOT EXISTS tasks(run TEXT,id TEXT,role TEXT,detail TEXT,PRIMARY KEY(run,id,role));
    CREATE TABLE IF NOT EXISTS failures(run TEXT,id TEXT,reason TEXT,PRIMARY KEY(run,id));
    CREATE TABLE IF NOT EXISTS runs(id TEXT PRIMARY KEY, summary TEXT);
    """)
    return db

def blocked(db,row):
    return any(db.execute("SELECT 1 FROM suppressed WHERE identity=?",(v,)).fetchone()
               for v in identities(row))

def handle_reply(db,lead_id,reply):
    from engagement import classify
    label=classify(reply)
    row=db.execute("SELECT report,status FROM leads WHERE id=?",(lead_id,)).fetchone()
    if not row: raise KeyError(lead_id)
    lead=json.loads(row[0])["lead"]
    reply=" ".join(reply.casefold().replace("’","'").split())
    if row[1]=="suppressed" or label in ("opt_out","negative") or blocked(db,lead) or re.search(r"\b(stop|remove|unsubscribe|opt[ -]?out|do not|don'?t|never|no more|not interested|leave me alone|take me off|no thanks|decline|no thank you|no longer|no contact|not now)\b",reply):
        with db:
            db.executemany("INSERT OR IGNORE INTO suppressed VALUES (?)",[(v,) for v in identities(lead)])
            for lid,report in db.execute("SELECT id, report FROM leads").fetchall():
                if blocked(db,json.loads(report)["lead"]):
                    db.execute("UPDATE leads SET status='suppressed' WHERE id=?",(lid,))
        return "suppressed"
    if row[1]=="hold": return "hold"
    status="review_demo" if label in ("demo","interested") else "manual_review"
    with db: db.execute("UPDATE leads SET status=? WHERE id=?",(status,lead_id))
    return status

def run(db,records,today,workers=3):
    if not 1<=workers<=4 or len(records)>50: raise ValueError("batch limit")
    team=build_team()
    run_id=fingerprint([VERSION,today,records,datetime.now(timezone.utc).isoformat()])[:16]
    seen=set(); queued=[]; reports=[]; holds=[]
    prior={}
    for lid,payload,status in db.execute("SELECT id,report,status FROM leads"):
        for ident in identities(json.loads(payload)["lead"]):
            prior[ident]=(lid,status)
    for i,r in enumerate(records):
        try:
            ids=identities(r)
            if blocked(db,r): raise ValueError("suppressed")
            lid=fingerprint(ids[0])[:16]
            if any(v in prior and prior[v][0]!=lid for v in ids):
                raise ValueError("matches a previously reviewed contact")
            if any(v in prior and prior[v][1]!="draft_only" for v in ids):
                raise ValueError("existing reply requires review")
            if seen.intersection(ids): raise ValueError("duplicate")
            seen.update(ids)
            queued.append((i,r))
        except (ValueError,KeyError,TypeError,AttributeError) as e:
            holds.append((i,str(e)[:120]))
    def process(pair):
        i,r=pair
        for attempt in range(3):
            try:
                out=team.invoke({"lead":r,"today":today})
                return i,out,attempt
            except (TimeoutError,ConnectionError):
                if attempt<2: time.sleep(.05*(2**attempt))
            except Exception as exc:
                return i,None,type(exc).__name__+": "+str(exc)[:100]
        return i,None,"transient failure after 3 attempts"
    with ThreadPoolExecutor(max_workers=workers) as pool,db:
        for i,s,retries in pool.map(process,queued):
            if s is None:
                holds.append((i,retries)); continue
            lead=s["lead"]; lid=fingerprint(identities(lead)[0])[:16]
            if blocked(db,lead): holds.append((i,"suppressed")); continue
            s["id"]=lid
            db.execute("""INSERT INTO leads VALUES(?,?,'draft_only') ON CONFLICT(id)
                DO UPDATE SET report=excluded.report""",(lid,json.dumps(s)))
            for role,(objective,deps) in ROLES.items():
                item={"task_id":run_id+"/"+lid+"/"+role,"parent":run_id+"/"+lid,"lead_id":lid,
                      "objective":objective,"dependencies":deps,"required":["source","checked","review"],
                      "allowed":["local_evidence"],"budget_usd":0,"approval":"required before any external action",
                      "status":"completed","batch_retries":retries,"output":s[role]}
                db.execute("INSERT INTO tasks VALUES(?,?,?,?)",(run_id,lid,role,json.dumps(item)))
            reports.append(s)
        db.executemany("INSERT INTO failures VALUES(?,?,?)",[(run_id,str(i),reason) for i,reason in holds])
        reports.sort(key=lambda item:(-item["qualification"]["score"],item["lead"]["name"]))
        summary=dict(version=VERSION,id=run_id,as_of=today,accepted=len(reports),held=len(holds),
            drafts=sum(x["outreach"]["status"]=="review" for x in reports),spent=0,sent=0,collected=0)
        db.execute("INSERT INTO runs VALUES(?,?)",(run_id,json.dumps(summary)))
    return dict(summary=summary,reports=reports,holds=holds)

if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("file",type=Path)
    parser.add_argument("--db",required=True)
    parser.add_argument("--today",default=date.today().isoformat())
    args=parser.parse_args()
    print(json.dumps(run(open_store(args.db),json.loads(args.file.read_text()),args.today),indent=2))
