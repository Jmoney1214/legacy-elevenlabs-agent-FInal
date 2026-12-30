"""Private first-touch work queue. Decisions are internal records only."""
import argparse
import json
from datetime import date,datetime,timezone
from pathlib import Path
import re
from sales import open_store, fingerprint, blocked, handle_reply, audit, verification, research

def init(db):
    db.executescript("""
    CREATE TABLE IF NOT EXISTS proposals(
      ref TEXT PRIMARY KEY,lead_id TEXT NOT NULL,channel TEXT NOT NULL,content TEXT NOT NULL,
      state TEXT NOT NULL,checked TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS history(
      id INTEGER PRIMARY KEY,ref TEXT NOT NULL,at TEXT NOT NULL,event TEXT NOT NULL);
    """)

def log(db,ref,event):
    db.execute("INSERT INTO history(ref,at,event) VALUES(?,?,?)",
               (ref,datetime.now(timezone.utc).isoformat(),event))

def _source(db,lid,today):
    row=db.execute("SELECT report,status FROM leads WHERE id=?",(lid,)).fetchone()
    if not row or row[1]!="draft_only": raise ValueError("contact unavailable")
    report=json.loads(row[0]); lead=report["lead"]
    from qualification import guard
    guard(db,lid,lead,today)
    if blocked(db,lead): raise ValueError("suppressed")
    research({**report,"today":today});verification(report)
    if audit(report)!= {"auditor":report["auditor"]} or report["outreach"]["status"]!="review":
        raise ValueError("audit failed")
    return report

def hold(db,lid):
    with db:
        if db.execute("UPDATE leads SET status='hold' WHERE id=? AND status='draft_only'",(lid,)).rowcount!=1:
            raise ValueError("cannot hold this record")
        db.execute("UPDATE proposals SET state='hold' WHERE lead_id=? AND state IN ('pending','copy_reviewed')",(lid,))
        log(db,lid,"hold")
    return "hold"

def prepare(db,lid,contact,today):
    report=_source(db,lid,today)
    from qualification import guard
    guard(db,lid,report["lead"],today,contact["email"])
    if not re.fullmatch(r"[a-z0-9._+%-]+@[a-z0-9.-]+\.[a-z]{2,}",contact["email"]): raise ValueError("invalid email")
    if contact["source"]!=report["lead"]["source"] or contact["verified_on"]!=today:
        raise ValueError("recheck the source")
    if db.execute("SELECT 1 FROM suppressed WHERE identity=?",(contact["email"],)).fetchone():
        raise ValueError("suppressed inbox")
    for (existing,) in db.execute("SELECT content FROM proposals WHERE lead_id<>?",(lid,)):
        if json.loads(existing)["to"]==contact["email"]:
            raise ValueError("shared inbox requires review")
    for key in ("hook","question","subject"):
        if not 2<=len(contact[key])<=210 or re.search(r"\$|https?://|[<>\n\r]|guarantee|you miss|discount|\d+%",contact[key],re.I):
            raise ValueError("review wording")
    text=(f"Hi {report['lead']['name']} team,\n\n{contact['hook']} {contact['question']}\n\n"
          "I’m Justin. I built Riley, an AI receptionist that can take a service request when your team is busy. "
          "Would a two-minute walkthrough be useful?\n\nJustin")
    content={"channel":"manual_email","to":contact["email"],"subject":contact["subject"],"message":text,
             "source":contact["source"],"review":report["auditor"]["review_id"],"date":today,
             "lead_id":lid,"use":"internal_copy_only"}
    ref=fingerprint(content)
    guard(db,lid,report['lead'],today,contact['email'],ref)
    with db:
        if not db.execute("SELECT 1 FROM proposals WHERE ref=?",(ref,)).fetchone():
            db.execute("UPDATE proposals SET state='superseded' WHERE lead_id=? AND state IN ('pending','copy_reviewed')",(lid,))
            db.execute("INSERT INTO proposals VALUES(?,?,?,?,'pending',?)",(ref,lid,content["channel"],json.dumps(content),today))
            log(db,ref,"pending")
    return {**content,"ref":ref}

def decide(db,ref,decision,today):
    """Trusted operator only. Never constitutes sending permission."""
    if decision not in ("copy_reviewed","rejected"): raise ValueError("invalid decision")
    row=db.execute("SELECT lead_id,content,state,checked FROM proposals WHERE ref=?",(ref,)).fetchone()
    if not row or row[2]!="pending" or row[3]!=today: raise ValueError("unknown, obsolete or expired")
    payload=json.loads(row[1])
    report=_source(db,row[0],today)
    from qualification import guard
    if (fingerprint(payload)!=ref or payload["review"]!=report["auditor"]["review_id"]
        or payload["lead_id"]!=row[0] or db.execute("SELECT 1 FROM suppressed WHERE identity=?",(payload["to"],)).fetchone()):
        raise ValueError("recheck proposal")
    guard(db,row[0],report["lead"],today,payload["to"],ref)
    with db:
        if db.execute("UPDATE proposals SET state=? WHERE ref=? AND state='pending'",(decision,ref)).rowcount!=1:
            raise ValueError("decision conflict")
        log(db,ref,decision)
    return decision

def reply(db,lid,text,today):
    status=handle_reply(db,lid,text)
    if status=="hold": return {"status":"hold","next":"Owner review only","due_for_review":today}
    with db:
        for ref,content in db.execute("SELECT ref,content FROM proposals WHERE lead_id=?",(lid,)).fetchall():
            email=json.loads(content)["to"]
            if status=="suppressed":
                db.execute("INSERT OR IGNORE INTO suppressed VALUES(?)",(email,))
            db.execute("UPDATE proposals SET state=? WHERE ref=?",(status,ref))
            log(db,ref,status)
    return {"status":status,"due_for_review":None if status=="suppressed" else today,
            "next":{"suppressed":"No follow-up","review_demo":"Owner reviews timing and scope",
                    "manual_review":"Owner reviews reply before proceeding"}[status]}

if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("db")
    parser.add_argument("command",choices=["hold","prepare","copy_reviewed","rejected","reply","queue"])
    parser.add_argument("value",nargs="?")
    parser.add_argument("--lead")
    args=parser.parse_args()
    db=open_store(args.db);init(db)
    from engagement import ET
    today=datetime.now(ET).date().isoformat()
    if args.command=="prepare":
        result=[prepare(db,x["id"],x,today) for x in json.loads(Path(args.value).read_text())]
    elif args.command=="hold": result=hold(db,args.value)
    elif args.command=="reply": result=reply(db,args.lead,args.value,today)
    elif args.command=="queue":
        result=[dict(id=lid,ref=ref,status="expired" if checked!=today and status in ("pending","copy_reviewed") else status,checked=checked) for lid,ref,status,checked in
                db.execute("SELECT lead_id,ref,state,checked FROM proposals")]
    else: result=decide(db,args.value,args.command,today)
    print(json.dumps(result,indent=2))
