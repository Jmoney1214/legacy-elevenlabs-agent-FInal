"""Section 6. Review a private cohort in a new SQLite copy. No outbound operations."""
import argparse
from collections import Counter
from contextlib import closing
from datetime import date, datetime
import json
from pathlib import Path
import re
import sqlite3

import crm
import engagement
import funnel
import sales
from oversight import require

SIGNALS = {"intake_problems": "confirmed_intake_gap",
           "decision_access": "confirmed_buyer_access",
           "purchasing_potential": "confirmed_budget"}
PUBLIC = ("identity", "phone", "service", "call_cta", "after_hours")
REVIEW = set(PUBLIC) | {"id","checked","source","email","note","extra_sources","binding","coverage"}
KEY = re.compile(r"[a-zA-Z0-9_-]{3,96}")


def bind(lead, inbox=None):
    return sales.fingerprint([lead, inbox])


def assess(lead, check, today, inbox=None, signals=()):
    """Use an independent dated check plus separately reviewed direct evidence."""
    lid = sales.fingerprint(sales.host_key(lead["source"]))[:16]
    require(set(check) == REVIEW and check["id"] == lid and check["source"] == lead["source"]
            and check["binding"] == bind(lead, inbox), "review binding")
    require(check["checked"] == today and date.fromisoformat(today).isoformat() == today
            and 0 <= (date.fromisoformat(today) - date.fromisoformat(lead["checked"])).days <= 30,
            "refresh evidence")
    require(all(type(check[k]) is bool for k in PUBLIC)
            and (check["email"] is None if inbox is None else type(check["email"]) is bool)
            and check["coverage"] in {"staffed","unspecified"}
            and type(check["note"]) is str and 0 < len(check["note"]) <= 600,
            "invalid check")
    require(type(check["extra_sources"]) is list and all(
        sales.host_key(u) == sales.host_key(lead["source"]) for u in check["extra_sources"]),
        "wrong source")
    verified = check["identity"] and check["phone"] and check["service"]
    points = dict.fromkeys(sales.WEIGHTS, 0)
    if check["identity"] and check["service"] and lead["trade"].lower() in sales.TRADES:
        points.update(inbound_value=20, product_fit=10)
    if check["call_cta"] and check["phone"] and lead["call_cta"] is True:
        points["phone_dependence"] = 20
    if check["after_hours"] and lead["after_hours"] is True:
        points["after_hours"] = 15
    used = set()
    for s in signals:
        require(set(s) == {"lead_id","signal","kind","reference","recorded_by","reviewed_by",
                           "observed","reviewed","confirmed","binding"}, "signal schema")
        k = s["signal"]
        require(k in SIGNALS and s["kind"] == SIGNALS[k] and s["confirmed"] is True
                and s["lead_id"] == lid and s["binding"] == check["binding"]
                and all(KEY.fullmatch(s[f]) for f in ("reference","recorded_by","reviewed_by"))
                and s["recorded_by"].casefold() != s["reviewed_by"].casefold()
                and s["reference"] not in used and points[k] == 0, "unverified signal")
        observed, reviewed, current = map(date.fromisoformat,(s["observed"],s["reviewed"],today))
        require(observed <= reviewed <= current and (current-observed).days <= 30, "expired signal")
        used.add(s["reference"])
        points[k] = sales.WEIGHTS[k]
    score = sum(points.values())
    return dict(score=score, grade=sales.tier(score), points=points, verified=verified,
                unknown=[k for k in SIGNALS if not points[k]], coverage=check["coverage"],
                source=check["source"], note=check["note"], extra_sources=check["extra_sources"],
                evidence_ref=sales.fingerprint([check,signals]), send_allowed=False, external_actions=[])


def route(card, *, blocked, approved, budget):
    """The budget flag means a reviewed internal demo allocation, never permission to spend."""
    if blocked or not card["verified"]:
        return "hold"
    if card["grade"] == "Reject":
        return "reject"
    if card["grade"] == "C":
        return "research"
    if approved is not True:
        return "research"
    if card["grade"] == "A":
        return "demo_review" if budget is True else "budget_hold"
    return "copy_review"


def cohort(db, reviews, approved, today, signals=(), demo_budget=()):
    """Use the existing draft ledger, current suppression, CRM matches and research queue."""
    entries = [(lid,json.loads(raw)["lead"],state) for lid,raw,state in
               db.execute("SELECT id,report,status FROM leads")]
    existing = [r[0] for r in entries]
    promoted = {lid:lead for lid,lead,_ in entries}
    for domain, raw in db.execute("SELECT domain,facts FROM discovery_queue"):
        lead = json.loads(raw)
        require(domain == sales.host_key(lead["source"]), "candidate domain")
        lid = sales.fingerprint(domain)[:16]
        if lid in promoted:
            require(sales.identities(lead) == sales.identities(promoted[lid]), "conflicting discovery")
            continue
        entries.append((lid,lead,"candidate"))
    ids = {lid for lid,_,_ in entries}
    require(1 <= len(entries) <= 50 and len(entries) == len(ids) == len(reviews)
            and {r["id"] for r in reviews} == ids, "incomplete or duplicate cohort")
    require(type(demo_budget) in (tuple, list) and all(r["lead_id"] in ids for r in signals)
            and set(demo_budget) <= ids, "unknown lead")
    proofs = {r["id"]: r for r in reviews}
    require(len({s["reference"].casefold() for s in signals}) == len(signals),
            "direct evidence cannot be reused")
    identity_count = Counter(v for _,lead,_ in entries for v in set(sales.identities(lead)))
    eligible = {row["lead_id"]:row for row in engagement.campaign(db,today)}
    allowed = {x["domain"]:x for x in approved}
    require(len(allowed) == len(approved) == len({x["id"] for x in approved}), "ambiguous CRM match")
    require(set(allowed) <= {sales.identities(lead)[0] for _,lead,_ in entries},
            "unmatched company")
    results = []
    for lid,lead,state in entries:
        identities = sales.identities(lead)
        require(lid == sales.fingerprint(identities[0])[:16], "invalid lead identity")
        if state != "candidate":
            sales.research({"lead":lead,"today":today})
            sales.verification({"lead":lead})
        else:
            from discovery import _candidate
            require(_candidate(lead,today) == lead, "unreviewed candidate")
        inboxes = {json.loads(raw)["to"] for raw, in db.execute(
            "SELECT content FROM proposals WHERE lead_id=? AND state IN ('pending','copy_reviewed')",(lid,))}
        require(len(inboxes) <= 1, "ambiguous inbox")
        inbox = next(iter(inboxes), None)
        proof = proofs[lid]
        direct = [s for s in signals if s["lead_id"] == lid]
        card = assess(lead,proof,today,inbox,direct)
        reasons = []
        if not card["verified"]:
            reasons.append("source conflict")
        if state not in ("candidate","draft_only"):
            reasons.append("current state " + state)
        if any(identity_count[i] > 1 for i in identities):
            reasons.append("duplicate identity")
        if sales.blocked(db,lead):
            reasons.append("suppressed")
        if db.execute("SELECT 1 FROM opportunity WHERE lead=?",(lid,)).fetchone():
            reasons.append("existing deal")
        company = allowed.get(identities[0])
        if company and (company["name"] != lead["name"] or not company["id"].isdigit()):
            reasons.append("CRM mismatch")
        if inbox and (proof["email"] is not True or lid not in eligible or eligible[lid]["to"] != inbox):
            reasons.append("inbox or draft needs review")
        if company and not inbox:
            reasons.append("no current reviewed inbox")
        action = route(card, blocked=bool(reasons), approved=bool(company and inbox),
                       budget=lid in demo_budget)
        results.append(dict(**card,id=lid,name=lead["name"],trade=lead["trade"],city=lead["city"],
                    service=lead["service"],reviewed=today,action=action,holds=reasons,
                    crm_id=company["id"] if company else None, candidate=state=="candidate",
                    binding=proof["binding"],draft_ref=eligible.get(lid,{}).get("ref"),
                    email_verified=proof["email"] is True))
    return dict(day=today,rows=results,counts=dict(Counter(r["action"] for r in results)),
                journal=funnel.summary(db,existing),external_actions=[])


def persist(db, report):
    """One immutable screening checkpoint per disposable workbench copy."""
    with crm.local_transaction(db):
        db.execute("""CREATE TABLE qualification_v1(
          lead TEXT PRIMARY KEY, checked TEXT NOT NULL, card TEXT NOT NULL, digest TEXT NOT NULL)""")
        for card in report["rows"]:
            db.execute("INSERT INTO qualification_v1 VALUES(?,?,?,?)",
                       (card["id"],report["day"],json.dumps(card),sales.fingerprint(card)))
            if card["action"] == "hold":
                db.execute("UPDATE leads SET status='hold' WHERE id=? AND status='draft_only'",(card["id"],))
                db.execute("UPDATE proposals SET state='hold' WHERE lead_id=? AND state IN ('pending','copy_reviewed')",
                           (card["id"],))


def guard(db, lid, lead, today, inbox=None, ref=None):
    """Existing pre-screening databases retain their prior workflow. Screened copies fail closed."""
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='qualification_v1'").fetchone():
        return
    row = db.execute("SELECT checked,card,digest FROM qualification_v1 WHERE lead=?", (lid,)).fetchone()
    require(row and row[0] == today, "refresh qualification")
    card = json.loads(row[1])
    require(sales.fingerprint(card) == row[2] and card["id"] == lid and card["reviewed"] == today
            and card["action"] in ("copy_review","demo_review") and not card["holds"]
            and card["email_verified"] and card["crm_id"] and card["verified"], "qualification hold")
    require(ref is None or ref == card["draft_ref"], "draft changed after qualification")
    draft = db.execute("SELECT p.content, p.state, l.status FROM proposals p JOIN leads l ON l.id=p.lead_id "
                       "WHERE p.ref=? AND p.lead_id=?", (card["draft_ref"],lid)).fetchone()
    require(draft and (draft[1] in engagement.ACTIVE or
            (draft[2] in ("review_demo","opportunity") and draft[1] in ("review_demo","superseded"))),
            "missing reviewed draft")
    payload = json.loads(draft[0])
    require(sales.fingerprint(payload) == card["draft_ref"] and card["binding"] == bind(lead,payload["to"])
            and (inbox is None or inbox == payload["to"]), "changed qualification")


def make_copy(source, target, inputs, today):
    """Never overwrite an operational database. On any error the temporary copy is discarded."""
    import tempfile, os
    require(not target.exists() and target.parent.exists(), "choose new private destination")
    with tempfile.TemporaryDirectory(dir=target.parent) as folder:
        tmp = Path(folder)/"screened.sqlite"
        with closing(sqlite3.connect(source.resolve(strict=True).as_uri()+"?mode=ro",uri=True)) as src, \
             closing(sqlite3.connect(tmp)) as db:
            src.backup(db)
            # Only this disposable copy loses the old daily screen. Keep the operational history.
            db.execute("DROP TABLE IF EXISTS main.qualification_v1")
            report = cohort(db,today=today,**inputs)
            persist(db,report)
            require(db.execute("PRAGMA integrity_check").fetchone()[0] == "ok", "database integrity")
        tmp.chmod(0o600)
        os.link(tmp,target)
    return report


if __name__ == "__main__":
    import os
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("target", type=Path)
    parser.add_argument("inputs", type=Path)
    args = parser.parse_args()
    inputs = json.loads(args.inputs.read_text(),object_pairs_hook=engagement._unique)
    print(json.dumps(make_copy(args.source,args.target,inputs,datetime.now(engagement.ET).date().isoformat())))
