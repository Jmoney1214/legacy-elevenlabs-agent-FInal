"""Offline QA for a dated private snapshot. No permission to send or book.

Run python rehearse_batch.py --db PATH --day YYYY-MM-DD --expect 5
Use a local, trusted backup. Work only in separate in-memory copies. Simulate
the historical review day without making expired drafts usable again.
"""
import argparse
from collections import Counter
from contextlib import closing
from datetime import date, datetime, time
import json
from pathlib import Path
import sqlite3

import crm
import engagement
import fulfillment
import receptionist
from team import Team


def check(condition, message):
    if not condition:
        raise RuntimeError(message)


def rejected(operation):
    try:
        operation()
    except ValueError:
        return
    raise RuntimeError("Unexpected acceptance of a blocked action")


def exercise(copy, item, day):
    """Run against one fresh memory copy using invented replies and costs."""
    check(copy.execute("PRAGMA database_list").fetchone()[2] == "", "Memory copy required")
    worker = Team(copy)
    lid = item["lead_id"]
    trade = crm.eligible(copy, lid)["trade"].lower()
    check(trade in {"electrical", "roofing", "hvac", "plumbing"}, "Unsupported fixture")
    check(not item["send_allowed"] and not item["follow_up_allowed"], "Outbound flag")
    check(not copy.execute("SELECT 1 FROM opportunity WHERE lead=?", (lid,)).fetchone(),
          "Existing opportunity on pending draft")

    def run(role, **args):
        result = worker.dispatch({"role": role, "args": args})
        check(not result.get("external_actions"), "Unexpected action")
        return result

    def advance(stage, quote=None):
        pointers = {field: "qa-" + field for field in crm.FLOW[stage][2]}
        if quote:
            pointers["approved_quote"] = quote["ref"]
        return run("crm", lid=lid, key=f"qa-{lid}-{stage}", stage=stage, refs=pointers)

    now = datetime.combine(date.fromisoformat(day), time(8), engagement.ET)
    inbound = dict(lid=lid, key=f"qa-demo-{lid}", text="Could I see a demo?")
    check(run("reply", **inbound)["state"] == "review_demo", "Demo routing")
    check(run("reply", **inbound)["replay"], "Duplicate reply")
    check(advance(0)["stage"] == crm.FLOW[0][0] and advance(0)["replay"], "Stage replay")
    advance(1)
    slots = run("appointment", lid=lid, now=now.isoformat(), busy=[])
    check(not slots["booked"] and len(set(slots["tentative"])) == 2, "Tentative slots")
    advance(2)
    _, terms, _, _ = fulfillment.example()
    rejected(lambda: worker.proposal(lid, terms))
    advance(3)
    hold = run("closing", lid=lid, terms=dict(terms, economics_reviewed=False))
    check(hold["status"] == "cost_review" and hold["payment_request_draft"] is None, "Cost hold")
    q = run("closing", lid=lid, terms=terms)
    check(q["status"] == "draft_only" and not q["send_enabled"], "Quote not draft-only")
    for i in (4, 5, 6):
        advance(i, q)
    rejected(lambda: crm.advance(copy, lid, "qa-won", crm.WON, {}))
    profile = dict(receptionist.load_profile(trade), tenant_id=fulfillment.tenant_for(lid),
                   booking="off", transfer="off")
    check(profile["industry"].lower() == trade, "Wrong industry")
    pending = fulfillment.receipt_template(q, profile)
    rejected(lambda: worker.onboard(lid, q, pending, profile))
    simulated = dict(pending, fixture_settled=True, amount_cents=q["setup_due_cents"],
                     owner_signoff=True, customer_signoff=True)
    qa = run("onboarding", lead_id=lid, quote=q, receipt=simulated, profile=profile)
    manifest = qa["manifest"]
    check(qa["status"] == "qa_only" and not qa["payment_verified"] and not qa["deployment_enabled"]
          and qa["collected_cents"] == 0 and manifest["demo_only"] and not manifest["dispatch_enabled"]
          and manifest["tenant_id"] == profile["tenant_id"] and manifest["name"].startswith(profile["business"])
          and not manifest["conversation_config"]["agent"]["prompt"]["tool_ids"], "Unsafe preview")
    check(run("reply", lid=lid, key=f"qa-stop-{lid}", text="Stop")["state"] == "suppressed",
          "Opt-out failed")
    check(run("reply", **inbound)["state"] == "suppressed", "Replay undid suppression")
    rejected(lambda: worker.appointments(lid, now.isoformat(), []))
    rejected(lambda: worker.onboard(lid, q, simulated, profile))
    check(copy.execute("SELECT COUNT(*) FROM journal WHERE lead=?", (lid,)).fetchone()[0] == 9,
          "Unexpected event count")
    return trade


def rehearse(path, day, expect=5):
    if expect < 1 or expect > 50:
        raise ValueError("Choose 1–50 pending proposals")
    source = Path(path).resolve(strict=True).as_uri() + "?mode=ro"
    with closing(sqlite3.connect(source, uri=True)) as db, closing(sqlite3.connect(":memory:")) as snapshot:
        db.execute("PRAGMA query_only=ON")
        db.backup(snapshot)
        items = [r for r in engagement.campaign(snapshot, day) if r["state"] == "pending"]
        check(len(items) == expect, "Unexpected number of eligible pending drafts")
        counts = Counter()
        for item in items:
            with closing(sqlite3.connect(":memory:")) as copy:
                snapshot.backup(copy)
                counts[exercise(copy, item, day)] += 1
        check(len({fulfillment.tenant_for(x["lead_id"]) for x in items}) == expect, "Tenant overlap")
    return dict(snapshot_day=day, simulation_only=True, passed=sum(counts.values()), trades=dict(counts),
                receipt="synthetic", live_bookings=0, external_actions=[], collected_cents=0)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", required=True)
    parser.add_argument("--day", required=True)
    parser.add_argument("--expect", type=int, default=5)
    args = parser.parse_args()
    print(json.dumps(rehearse(args.db, args.day, args.expect), indent=2))
