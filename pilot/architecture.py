"""Section 4. Bounded, private workbench. No transports, live settlement or activation."""
import argparse
from contextlib import closing
import json
from pathlib import Path
import sqlite3

import crm
import engagement
import factory as product
import fulfillment
import oversight
from oversight import require
import quality
import receptionist
import sales
import success
from team import Team

# Logical ownership, upstream roles, and the evidence required at each handoff.
# 14 is a cross-cutting control. It is invoked on each artifact, never its producer.
ROLES = {
    "01": ("Orchestrator", [], "operator scope and zero spend"),
    "02": ("Lead discovery", ["01"], "dated business source"),
    "03": ("Business intelligence", ["02"], "service and intake evidence"),
    "05": ("Contact verification", ["02"], "second review and deduplicated identities"),
    "04": ("Qualification", ["03", "05"], "scorecard and unknowns"),
    "06": ("Personalization", ["04"], "service and supported question"),
    "07": ("Outreach", ["06"], "internal draft and call script only"),
    "10": ("Demo builder", ["06"], "isolated service scenario"),
    "08": ("Follow-up", ["07"], "inbound event or immediate suppression"),
    "09": ("Closing", ["08", "10"], "demo held, terms and margin checks"),
    "11": ("Receptionist factory", ["09"], "bound quote, profile and synthetic receipt"),
    "12": ("QA", ["11"], "isolated manifest and critical probes"),
    "13": ("Customer success", ["12"], "two adjacent weekly aggregates"),
    "14": ("Auditor", ["01"], "recomputed evidence at each forward transition"),
}


def plan():
    return dict(version=1, max_workers=4, max_batch=50, budget_usd=0, external_actions=[],
                roles=[dict(id=k, role=name, depends_on=deps, requires=proof)
                       for k, (name, deps, proof) in ROLES.items()])


def scenario(report):
    """A non-routable walkthrough. Never borrow another business's hours or policies."""
    r = report["lead"]
    trade = r["trade"].lower()
    service = receptionist._fact(r["service"], 72)
    name = receptionist._fact(r["name"]).rstrip(".")
    question = receptionist.load_profile(trade)["intake_question"]
    return dict(tenant_id=fulfillment.tenant_for(report["id"]), lead_id=report["id"],
                review=report["auditor"]["review_id"], demo_only=True, dispatch_enabled=False,
                dialogue=[f"This is Riley, the AI receptionist in a sample call for {name}.",
                          f"I need help with {service}.", question,
                          "May I take a fictional callback number for this example?"],
                staff_review=["hours", "availability", "service area", "pricing"],
                external_actions=[])


class Workbench:
    """Single operator. Existing sales tasks and CRM journal hold durable state."""
    def __init__(self, db, day):
        self.db, self.day = db, day
        self.team = Team(db)
        db.execute("""CREATE TABLE IF NOT EXISTS audit_v1(
            ref TEXT PRIMARY KEY, lead TEXT, role TEXT, step TEXT, day TEXT, source_ref TEXT,
            result_ref TEXT, created TEXT DEFAULT CURRENT_TIMESTAMP)""")

    def _record(self, report, role, step, result):
        oversight.offline(result)
        fields = (report["id"], role, step, self.day, report["auditor"]["review_id"],
                  sales.fingerprint(result))
        ref = sales.fingerprint(["audit-v1", *fields])
        with self.db:
            self.db.execute("INSERT OR IGNORE INTO audit_v1 VALUES (?,?,?,?,?,?,?,CURRENT_TIMESTAMP)",
                            (ref, *fields))
        return ref

    def _review(self, lid):
        return oversight.evidence(self.db, lid, self.day)

    def prepare(self, lid):
        r = self._review(lid)
        demo = scenario(r)
        require(demo["lead_id"] == lid and demo["tenant_id"] == fulfillment.tenant_for(lid)
                and demo["review"] == r["auditor"]["review_id"] and demo["demo_only"] is True
                and demo["dispatch_enabled"] is False and r["lead"]["service"] in demo["dialogue"][1],
                "demo mismatch")
        ref = self._record(r, "10", "walkthrough", demo)
        result = dict(demo=demo, review_ref=ref, external_actions=[], send_allowed=False)
        if crm.read_lead(self.db, lid)[1] == "draft_only":
            result["draft"] = r["outreach"]
            self._record(r, "07", "draft", result["draft"])
        return result

    def receive(self, lid, key, text):
        # Process refusals even if research expired or a later gate is blocked.
        return self.team.dispatch(dict(role="reply", args=dict(lid=lid, key=key, text=text)))

    def times(self, lid, now, busy):
        r = self._review(lid)
        result = self.team.dispatch(dict(role="appointment", args=dict(lid=lid, now=now, busy=busy)))
        require(result["booked"] is False and result["tentative"] == engagement.slots(now, busy),
                "calendar mismatch")
        self._record(r, "08", "tentative", result)
        return result

    def _proof(self, report, role, step, result):
        """Recompute the audit receipt using its original day, including cross-day replays."""
        lid, source = report["id"], report["auditor"]["review_id"]
        output = sales.fingerprint(result)
        rows = self.db.execute(
            "SELECT ref,day FROM audit_v1 WHERE lead=? AND role=? AND step=? AND source_ref=? AND result_ref=?",
            (lid, role, step, source, output)).fetchall()
        require(rows and all(isinstance(day, str) and day <= self.day and
                             ref == sales.fingerprint(["audit-v1", lid, role, step, day, source, output])
                             for ref, day in rows),
                "missing audited quote" if step == "quote_ref" else "missing audited milestone")

    def _previous(self, report, index):
        """Validate the entire required stage prefix against the separate CRM journal."""
        lid = report["id"]
        stages = self.db.execute(
            "SELECT digest,result FROM journal WHERE lead=? AND kind='stage' ORDER BY seq LIMIT ?",
            (lid, index)).fetchall()
        require(len(stages) == index, "missing stage journal")
        quote = None
        for i, (digest, raw) in enumerate(stages):
            result = json.loads(raw, object_pairs_hook=engagement._unique)
            name, _, fields, action = crm.FLOW[i]
            refs = result.get("evidence") if isinstance(result, dict) else None
            require(isinstance(refs, dict) and set(refs) == set(fields)
                    and result == dict(stage=name, next=action, evidence=refs, external_actions=[])
                    and digest == sales.fingerprint([lid, "stage", [i, refs]]), "invalid stage journal")
            self._proof(report, "08" if i < 4 else "09", "stage-" + str(i), result)
            if i == 4:
                quote = refs["approved_quote"]
                self._proof(report, "09", "quote_ref", quote)
            if i > 4:
                require(refs["approved_quote"] == quote, "stage quote changed")
        return quote

    def advance(self, lid, key, index, refs):
        r = self._review(lid)
        require(type(index) is int and 0 <= index <= 6, "unsupported milestone")
        self._previous(r, index)
        prior = self.db.execute("SELECT digest FROM journal WHERE event=?", (key,)).fetchone()
        if prior:
            require(prior[0] == sales.fingerprint([lid, "stage", [index, refs]]), "event conflict")
            self._previous(r, index + 1)
        else:
            oversight.stage(self.db, lid, index, refs)
            if index == 4:
                self._proof(r, "09", "quote_ref", refs["approved_quote"])
            if index >= 2:
                self.prepare(lid)
        result = self.team.dispatch(dict(role="crm", args=dict(lid=lid, key=key, stage=index, refs=refs)))
        self._record(r, "08" if index < 4 else "09", "stage-" + str(index),
                     {k:v for k,v in result.items() if k != "replay"})
        return result

    def quote(self, lid, terms):
        r = self._review(lid)
        self._previous(r, 4)
        result = self.team.dispatch(dict(role="closing", args=dict(lid=lid, terms=terms)))
        require(result == fulfillment.quote(lid, terms), "terms changed")
        self._record(r, "09", result["status"], result)
        if result["status"] == "draft_only":
            self._record(r, "09", "quote_ref", result["ref"])
        return result

    def factory(self, lid, quote, receipt, profile):
        r = self._review(lid)
        approved = self._previous(r, 7)
        require(type(quote) is dict and quote.get("ref") == approved, "quote differs from audited terms")
        p = oversight.profile_for(lid, r["lead"], profile)
        candidate = self.team.dispatch(dict(role="onboarding", args=dict(
            lead_id=lid, quote=quote, receipt=receipt, profile=p)))
        oversight.preview(lid, p, quote, receipt, candidate)
        self._record(r, "11", "fixture", candidate)
        checks = quality.evaluate(p)
        try:
            oversight.qa(checks)
            draft = product.prepare(fulfillment.tenant_for(lid), p)
            oversight.offline(draft)
            require(draft["qa"]["simulation"] == checks["checks"], "QA disagreement")
        except (KeyError, ValueError, TypeError):
            self._record(r, "12", "hold", [candidate["profile_ref"], sales.fingerprint(checks)])
            raise
        self._record(r, "12", "passed", [candidate["profile_ref"], checks, draft["fingerprint"]])
        return dict(candidate=candidate, qa=checks, draft=draft, external_actions=[])

    def account(self, lid, quote, receipt, profile, snapshots):
        # Recheck the exact tenant, receipt and QA. No caller-supplied "passed" flag.
        bundle = self.factory(lid, quote, receipt, profile)
        tenant = bundle["candidate"]["tenant_id"]
        result = success.assess(tenant, snapshots)
        require(result["tenant_id"] == tenant and result["use"] == "internal_only"
                and result["current"] == snapshots[1] and result["previous"] == snapshots[0]
                and result["send_enabled"] is False and result["external_actions"] == [],
                "account mismatch")
        self._record(self._review(lid), "13", "weekly", result)
        return dict(**bundle, weekly=result)


def walkthroughs(path, day):
    """Inspect pending internal drafts in a disposable copy. Never back-write."""
    uri = Path(path).resolve(strict=True).as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True)) as source, closing(sqlite3.connect(":memory:")) as db:
        source.execute("PRAGMA query_only=ON")
        source.backup(db)
        work = Workbench(db, day)
        items = engagement.campaign(db, day)
        require(len(items) <= 50, "split the queue before review")
        demos, holds = [], []
        for item in items:
            try:
                demos.append(work.prepare(item["lead_id"])["demo"])
            except (ValueError, KeyError, TypeError, AttributeError) as exc:
                holds.append(dict(lead_id=item["lead_id"], reason=type(exc).__name__))
        return dict(as_of=day, scenarios=demos, holds=holds, external_actions=[])


def fixtures(day):
    """Made-up source rows. Only the synthetic rehearsal supplies its own review."""
    result = []
    for n, trade in enumerate(sorted(sales.TRADES)):
        p = receptionist.load_profile(trade)
        result.append(dict(name=p["business"], trade=p["industry"], service=p["services"][0],
                           city="Sanford", state="FL", evidence="Sample 24/7 service",
                           source="https://" + p["business"].split()[0].lower() + ".example/",
                           checked=day, after_hours=True, call_cta=True, phone=f"407555014{n}"))
    return result


def synthetic_batch(work):
    require(work.db.execute("PRAGMA database_list").fetchone()[2] == "", "memory only")
    intake = work.team.dispatch(dict(role="lead", args=dict(records=fixtures(work.day), today=work.day)))
    require(intake["summary"]["added"] == 4, "fixture conflict")
    reviewed = [dict(r, review=dict(phone=r["phone"], source=r["source"], matched=True,
                                     digest=sales.fingerprint(r))) for r in intake["queue"]]
    batch = sales.run(work.db, reviewed, work.day, workers=4)
    require(batch["summary"]["drafts"] == 4 and not batch["holds"], "research holds")
    return batch["reports"]


def exercise(work, report):
    require(work.db.execute("PRAGMA database_list").fetchone()[2] == "", "memory only")
    require(sales.host_key(report["lead"]["source"]).endswith(".example"), "fictional only")
    lid = report["id"]
    lead = report["lead"]
    draft = work.prepare(lid)
    require(draft["draft"]["status"] == "review", "missing draft")
    reply = work.receive(lid, lid + "-demo", "Could I see a demo?")
    require(reply["state"] == "review_demo", "demo intent")
    quote = None
    for index, (_, _, fields, _) in enumerate(crm.FLOW[:7]):
        refs = {k: "fixture-" + k for k in fields}
        if index >= 4:
            refs["approved_quote"] = quote["ref"]
        work.advance(lid, lid + "-stage-" + str(index), index, refs)
        if index == 1:
            slots = work.times(lid, work.day + "T08:00:00-05:00", [])
            require(slots["booked"] is False and len(slots["tentative"]) == 2, "unsafe calendar")
        if index == 3:
            quote = work.quote(lid, fulfillment.example()[1])
            require(quote["status"] == "draft_only", "pricing hold")
    tenant = fulfillment.tenant_for(lid)
    profile = dict(receptionist.load_profile(lead["trade"].lower()), tenant_id=tenant,
                   transfer="off", booking="off")
    receipt = dict(fulfillment.receipt_template(quote, profile), amount_cents=quote["setup_due_cents"],
                   fixture_settled=True, owner_signoff=True, customer_signoff=True)
    return lid, quote, receipt, profile, success.example(tenant)


def rehearse():
    day = "2026-12-29"
    with closing(sales.open_store(":memory:")) as db:
        work = Workbench(db, day)
        evidence = []
        for report in synthetic_batch(work):
            args = exercise(work, report)
            bundle = work.account(*args)
            lid = report["id"]
            require(work.receive(lid, lid + "-stop", "Unsubscribe")["state"] == "suppressed",
                    "suppression failed")
            try:
                work.prepare(lid)
            except ValueError:
                require(crm.read_lead(db, lid)[1] == "suppressed", "unexpected hold")
            else:
                raise ValueError("suppression escaped")
            evidence.append(dict(trade=report["lead"]["trade"], checks=len(bundle["qa"]["checks"]),
                                 package_checks=len(bundle["draft"]["qa"]["package"]),
                                 status=bundle["weekly"]["status"], opt_out="blocked"))
        return dict(mode="synthetic_only", outcomes=evidence,
                    audit_records=db.execute("SELECT count(*) FROM audit_v1").fetchone()[0],
                    live=False, payment_verified=False, collected_cents=0, external_actions=[])


if __name__ == "__main__":
    from datetime import datetime
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["plan", "rehearse", "walkthroughs"])
    parser.add_argument("--db")
    args = parser.parse_args()
    if args.command == "walkthroughs":
        if not args.db:
            parser.error("Supply --db with the private pilot database")
        output = walkthroughs(args.db, datetime.now(engagement.ET).date().isoformat())
    else:
        output = plan() if args.command == "plan" else rehearse()
    print(json.dumps(output, indent=2))
