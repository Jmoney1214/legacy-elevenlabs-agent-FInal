"""Local public-source intake. Nothing is fetched, approved, drafted or sent.

Input is a JSON array of candidate facts copied from a public business website,
using the sales lead fields without review. Reopen each URL independently before
issuing review evidence. Brand matching is a filter, never proof of ownership.
"""
from __future__ import annotations

import argparse
from datetime import date
import json
from pathlib import Path
import re
from urllib.parse import urlsplit

TOWNS = ("Jacksonville", "Fort Myers", "Lakeland", "Gainesville", "Tallahassee",
         "West Palm Beach", "Fort Lauderdale", "Pensacola", "Melbourne", "Ocala",
         "Cape Coral", "Naples", "Sanford", "Sarasota", "Tampa", "Orlando")
TRADES = ("plumbing", "HVAC", "electrical", "roofing")
DIRECTORIES = ("google.com", "goo.gl", "bing.com", "yelp.com", "facebook.com",
               "instagram.com", "angi.com", "bbb.org", "thumbtack.com", "linkedin.com",
               "yellowpages.com", "homeadvisor.com", "mapquest.com", "nextdoor.com",
               "youtube.com", "tiktok.com", "x.com", "bit.ly", "linktr.ee", "houzz.com")
GENERIC = set("the and inc llc co company services service contractor roofing plumbing "
              "electrical electric air cooling heating hvac repair florida fl".split())
FIELDS = {"name","city","state","trade","service","phone","source","checked",
          "after_hours","call_cta","evidence"}


def briefs(today, count=4):
    """Rotate a full trade mix daily. Every town sees every trade in 16 days."""
    if type(count) is not int or not 1 <= count <= 50:
        raise ValueError("brief limit")
    day = date.fromisoformat(today).toordinal()
    result = []
    for i in range(count):
        n, lane = divmod(i, len(TRADES))
        town = TOWNS[(day + n + lane * 3) % len(TOWNS)]
        trade = TRADES[lane]
        result.append(dict(city=town, state="FL", trade=trade,
            query=f'{town} Florida {trade} "24/7" emergency service call contact',
            required=sorted(FIELDS), route="inspect official website", budget_usd=0))
    return result


def _official(name, url):
    from sales import host_key
    host = host_key(url)
    parsed = urlsplit(url)
    if (parsed.port is not None or "@" in parsed.netloc or parsed.query or parsed.fragment
            or not re.fullmatch(r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,24}", host)
            or any(host == d or host.endswith("."+d) for d in DIRECTORIES)):
        raise ValueError("official website required")
    # Restrict to a plausible company domain. No matches using subdomains or paths.
    label = host.split(".")[-2].replace("-", "")
    words = [w for w in re.findall("[a-z0-9]+", name.lower()) if w not in GENERIC and len(w)>=3]
    if not any(w in label for w in words):
        raise ValueError("confirm brand domain manually")
    return host


def _candidate(row, today):
    from sales import phone_key, research
    if not isinstance(row, dict) or not FIELDS <= row.keys() <= FIELDS | {"staffed","second_source"}:
        raise ValueError("expected unreviewed public facts")
    if not all(isinstance(row[k], str) for k in FIELDS - {"call_cta","after_hours"}):
        raise ValueError("invalid evidence")
    if "second_source" in row and not isinstance(row["second_source"], str):
        raise ValueError("invalid secondary source")
    item = {**row, "phone":phone_key(row["phone"])}
    if not re.search("[a-zA-Z]", item["name"]):
        raise ValueError("missing company name")
    _official(item["name"], item["source"])
    if "second_source" in item:
        _official(item["name"], item["second_source"])
    # Reuse source-age, launch scope and text checks. The blank review exists only
    # during schema validation and is never persisted or passed to verification.
    research({"lead":{**item,"review":dict.fromkeys(("source","matched","phone","digest"))},
              "today":today})
    if item["after_hours"] and not re.search(
            r"24[ /-]*(?:7|hour|hr)|around the clock|nights and weekends|any hour",item["evidence"],re.I):
        raise ValueError("after-hours signal needs evidence")
    return item


def _load(db, today):
    from sales import blocked, identities
    db.execute("CREATE TABLE IF NOT EXISTS discovery_queue(domain TEXT PRIMARY KEY, facts TEXT NOT NULL)")
    used = set()
    for (report,) in db.execute("SELECT report FROM leads"):
        used.update(identities(json.loads(report)["lead"]))
    queue = []
    for domain, facts in db.execute("SELECT domain, facts FROM discovery_queue ORDER BY domain").fetchall():
        row = json.loads(facts)
        try:
            row = _candidate(row,today)
            ids = identities(row)
            if blocked(db,row) or domain != ids[0] or used.intersection(ids):
                raise ValueError("ineligible")
        except ValueError:
            db.execute("DELETE FROM discovery_queue WHERE domain=?",(domain,))
            continue
        queue.append(row)
        used.update(ids)
    return used, queue


def pending(db, today):
    """Drop expired, suppressed and already promoted candidates before returning."""
    date.fromisoformat(today)
    with db:
        return _load(db,today)[1]


def ingest(db, records, today):
    """Return consolidated pending queue and per-input holds, without sales approval."""
    from sales import identities, blocked
    date.fromisoformat(today)
    if not isinstance(records,list) or len(records)>50:
        raise ValueError("import up to 50 records at a time")
    holds = []
    added = 0
    with db:
        if not db.in_transaction:
            db.execute("BEGIN IMMEDIATE")
        used, queue = _load(db,today)
        for i, r in enumerate(records):
            try:
                row = _candidate(r,today)
                ids = identities(row)
                if blocked(db,row):
                    raise ValueError("suppressed")
                if used.intersection(ids):
                    raise ValueError("existing contact or duplicate")
            except ValueError as exc:
                holds.append({"index":i,"reason":str(exc)[:120]})
                continue
            db.execute("INSERT INTO discovery_queue VALUES (?,?)",(ids[0],json.dumps(row,sort_keys=True)))
            used.update(ids)
            queue.append(row)
            added += 1
    return dict(summary=dict(added=added, held=len(holds), pending=len(queue),
                             next="independent_verification", spent=0, sent=0),
                queue=sorted(queue,key=lambda r:identities(r)[0]), holds=holds)


if __name__ == "__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("file",nargs="?",type=Path)
    parser.add_argument("--db")
    parser.add_argument("--today",default=date.today().isoformat())
    parser.add_argument("--count",type=int,default=4)
    args=parser.parse_args()
    if args.file:
        if not args.db:
            parser.error("use --db with the same private store used by sales.py")
        from sales import open_store
        db=open_store(args.db)
        try:
            out=ingest(db,json.loads(args.file.read_text()),args.today)
        finally:
            db.close()
    else:
        out=briefs(args.today,args.count)
    print(json.dumps(out,indent=2))
