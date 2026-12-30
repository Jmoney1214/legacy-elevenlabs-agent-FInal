"""Trusted connector snapshots into a local review ledger. No transport or approvals."""
import argparse
from contextlib import closing
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import re
import sqlite3
from urllib.parse import urlsplit

import availability
import crm
import engagement
from fulfillment import tenant_for
from oversight import require
from sales import fingerprint, identities
from storage import snapshot

SECTIONS = ("Email", "Proposal", "Appointment")
FIELDS = ("Setup fee", "Setup delivery cost", "Monthly fee", "Fixed monthly cost",
          "Included minutes", "Cost per minute", "Processing fee (%)", "Fixed fee per charge")


def hubspot(live, approved, baseline):
    """Match portal, approved IDs and the exact stage mapping. No inferred writes."""
    portal = str(live["accountId"])
    require(portal.isdigit() and 1 <= len(approved) <= 50, "portal or batch")
    pipeline, stage_ids = crm.binding(baseline)
    options = {r["name"]: [(o["value"], o["label"]) for o in r["options"]]
               for r in live["properties"]}
    require(len(live["properties"]) == 2 and options["pipeline"] == [(pipeline, crm.NAME)]
            and options["dealstage"] == list(zip(stage_ids, (s[0] for s in crm.FLOW))),
            "pipeline changed")
    found = {str(r["id"]): r for r in live["companies"]}
    require(len(found) == len(approved) == len(live["companies"])
            and set(found) == {r["id"] for r in approved}
            and len({r["domain"] for r in approved}) == len(approved), "ambiguous cohort")
    for record in approved:
        key = record["id"]
        received = found[key]
        require(key.isdigit() and received["archived"] is False
                and all(received["properties"][k] == record[k] for k in ("name", "domain")),
                "company changed")
        for item in (record, received):
            url = urlsplit(item["url"])
            require(url.scheme == "https" and url.netloc == "app.hubspot.com"
                    and url.path == f"/contacts/{portal}/record/0-2/{key}", "wrong portal")
    return dict(portal=portal, pipeline=pipeline, stages=stage_ids, write_enabled=False)


def read(path):
    return json.loads(path.read_text(), object_pairs_hook=engagement._unique)


def build(folder, db, now):
    config = read(folder/"phase3.json")
    today = engagement._aware(now).astimezone(engagement.ET).date().isoformat()
    require(config["day"] == today, "refresh expired review cohort")
    approved = read(folder/"companies.json")
    live = read(folder/"hub5.json")
    mapping = hubspot(live, approved, read(folder/"approved-pipeline.json"))
    require(engagement._aware(live["captured_at"]).astimezone(engagement.ET).date().isoformat() == today
            and engagement._aware(live["captured_at"]) <= engagement._aware(now), "refresh CRM")
    scenarios = read(folder/"scenarios.json")
    drafts = engagement.campaign(db, today)
    domains = {x["domain"]: x for x in approved}
    rows, tasks = [], []
    for item in drafts:
        lid = item["lead_id"]
        lead = crm.eligible(db, lid)
        domain = identities(lead)[0]
        if domain not in domains:
            continue
        company = domains[domain]
        require(lead["name"] == company["name"], "name mismatch")
        scene = scenarios[domain]
        require(type(scene) is list and len(scene) == 7 and all(type(s) is str for s in scene),
                "invalid scenario")
        refs = snapshot.task_rows(db, lid)
        require(bool(refs), "missing research tasks")
        tasks.extend(refs)
        rows.append(dict(**company, city=lead["city"], trade=lead["trade"], ref=item["ref"],
                         subject=item["subject"], message=item["message"], email=item["to"],
                         scene=scene, lead=lid))
    require(len(rows) == len(domains) == len({r["id"] for r in rows}), "missing eligible company")
    rows.sort(key=lambda r:list(domains).index(r["domain"]))
    expires, times = None, []
    try:
        busy = read(folder/"busy5.json")
        times = availability.suggest(busy, now)["tentative"]
        expires = (engagement._aware(busy["captured_at"]) + availability.TTL).isoformat()
    except (OSError, KeyError, ValueError, TypeError, AttributeError, OverflowError):
        pass  # missing or stale free/busy leaves no selectable times
    identity = fingerprint([today, rows, mapping, live["captured_at"], tasks])
    return dict(rows=rows, day=today, times=times, expires=expires, batch=identity,
                stageCount=len(mapping["stages"]), taskCount=len(tasks), portal=mapping["portal"])


def install(db):
    db.executescript("""
      CREATE TABLE IF NOT EXISTS batches_v1(
        batch TEXT PRIMARY KEY, day TEXT NOT NULL, summary TEXT NOT NULL);
      CREATE TABLE IF NOT EXISTS decisions_v1(
        batch TEXT, ref TEXT, section TEXT, choice TEXT, digest TEXT NOT NULL,
        payload TEXT NOT NULL, PRIMARY KEY(batch,ref,section));
      CREATE TABLE IF NOT EXISTS snapshots_v1(
        batch TEXT, ref TEXT, tenant TEXT, crm_id TEXT, lead TEXT,
        PRIMARY KEY(batch,ref), UNIQUE(batch,crm_id), UNIQUE(batch,lead));
    """)


def record(db, data):
    install(db)
    with crm.local_transaction(db):
        summary = dict(stages=data["stageCount"], tasks=data["taskCount"], companies=len(data["rows"]),
                       external_actions=[], budget_cents=0)
        db.execute("INSERT OR IGNORE INTO batches_v1 VALUES(?,?,?)",
                   (data["batch"], data["day"], json.dumps(summary)))
        for row in data["rows"]:
            db.execute("INSERT OR IGNORE INTO snapshots_v1 VALUES (?,?,?,?,?)",
                       (data["batch"],row["ref"],tenant_for(row["lead"]),row["id"],row["lead"]))
    return summary


def import_reviews(db, data, report, now):
    """Import an export only against a freshly revalidated cohort. Never modify CRM or holds."""
    require(set(report) == {"batch", "snapshot", "authorization", "decisions"}
            and report["authorization"] is False and report["snapshot"] == data["day"]
            and report["batch"] == data["batch"], "wrong snapshot or authorization")
    rows = {r["ref"]:r for r in data["rows"]}
    items = report["decisions"]
    require(type(items) is list and 1 <= len(items) <= len(rows)*3, "empty or oversized review")
    seen, inserted = set(), 0
    with crm.local_transaction(db):
        for item in items:
            ref, section = item["reviewRef"], item["section"]
            require(section in SECTIONS and ref in rows and (ref,section) not in seen, "unknown review")
            seen.add((ref, section))
            row = rows[ref]
            require(db.execute("SELECT 1 FROM snapshots_v1 WHERE batch=? AND ref=? AND crm_id=? AND lead=?",
                                (data["batch"],ref,row["id"],row["lead"])).fetchone(), "unknown cohort")
            require(set(item) <= {"business","hubspot","reviewRef","section","choice","at","note",
                                  "scenario","time"} and item["business"] == row["name"]
                    and item["hubspot"] == row["id"] and item["choice"] in ("Reviewed","Revise","Hold")
                    and type(item["note"]) is str and len(item["note"]) <= 2000, "invalid decision")
            at = engagement._aware(item["at"])
            require(at <= engagement._aware(now)
                    and at.astimezone(engagement.ET).date().isoformat() == data["day"], "wrong review day")
            if "time" in item:
                require(section == "Appointment" and item["time"] in data["times"]
                        and engagement._aware(now) < engagement._aware(data["expires"]), "expired preference")
            if "scenario" in item:
                require(section == "Proposal" and set(item["scenario"]) == set(FIELDS), "wrong worksheet")
                for v in item["scenario"].values():
                    require(type(v) is str and (not v or re.fullmatch(r"[0-9]{1,10}(?:\.[0-9]{1,8})?", v)),
                            "invalid worksheet value")
            key = (data["batch"],ref,section)
            prior = db.execute("SELECT digest FROM decisions_v1 WHERE batch=? AND ref=? AND section=?",key).fetchone()
            if prior:
                require(prior[0] == fingerprint(item), "decision conflict, review manually")
                continue
            db.execute("INSERT INTO decisions_v1 VALUES(?,?,?,?,?,?)",
                       (*key,item["choice"],fingerprint(item),json.dumps(item)))
            inserted += 1
    return dict(inserted=inserted, replay=len(items)-inserted, external_actions=[], authorization=False)


def run(folder, output=None, decisions=None):
    from desk import page
    now = datetime.now(timezone.utc)
    source = (folder/"sales2.sqlite").resolve(strict=True).as_uri()+"?mode=ro"
    with closing(sqlite3.connect(source, uri=True)) as db, closing(sqlite3.connect(folder/"review5.sqlite")) as log:
        db.execute("PRAGMA query_only=ON")
        db.execute("BEGIN")
        data = build(folder, db, now)
        if decisions:
            return import_reviews(log, data, read(decisions), now)
        summary = record(log, data)
        if output:
            with output.open("x", encoding="utf8") as f:
                f.write(page(data))
        return summary


if __name__ == "__main__":
    import os
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder",type=Path)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--output",type=Path)
    group.add_argument("--decisions",type=Path)
    print(json.dumps(run(**vars(parser.parse_args()))))
