"""Role 14. Independent local evidence checks. No authority to release work."""
import json
import crm
import fulfillment
import receptionist
import sales

CRITICAL = set("""isolated_manifest hours_and_transfer disclosure intake faq unknown urgent booking_off
emergency privacy refusal consent fictional_only failure no_early_writes callback
replay single_write storage_failure""".split())


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def offline(value):
    """Reject side-effect capabilities anywhere inside a reviewed artifact."""
    if isinstance(value, dict):
        for key, child in value.items():
            if key in {"external_actions", "allowed_external_actions", "tool_ids"}:
                require(child == [], "external capability")
            if key in {"send_allowed", "follow_up_allowed", "send_enabled", "write_enabled",
                       "booked", "deployment_enabled", "dispatch_enabled", "payment_verified"}:
                require(child is False, "unsafe flag")
            if key in {"sent", "collected_cents", "spent"}:
                require(type(child) is int and child == 0, "external outcome")
            offline(child)
    elif isinstance(value, (list, tuple)):
        for item in value:
            offline(item)


def evidence(db, lid, today):
    """Reopen the current record, including identities, on each forward step."""
    lead = crm.eligible(db, lid)
    report, state = db.execute("SELECT report,status FROM leads WHERE id=?", (lid,)).fetchone()
    r = json.loads(report)
    require(state in {"draft_only", "review_demo", "opportunity"}, "review or suppression hold")
    stage_row = db.execute("SELECT stage FROM opportunity WHERE lead=?", (lid,)).fetchone()
    require(stage_row is None or stage_row[0] in range(7), "closed or unknown opportunity")
    require(r["id"] == lid and r["lead"] == lead, "lead binding")
    fresh = {**r, "today": today}
    for check, field in [(sales.research, "research"), (sales.verification, "verification"),
                         (sales.qualify, "qualification"), (sales.audit, "auditor")]:
        require(check(fresh)[field] == r[field], "changed " + field)
    require(r["outreach"]["status"] == "review" and r["qualification"]["score"] >= 65,
            "needs additional evidence")
    offline(r["auditor"])
    return r


def qa(report):
    offline(report)
    require(report.get("external_actions") == [] and report.get("passed") is True
            and set(report["checks"]) == CRITICAL
            and all(v is True for v in report["checks"].values()), "QA evidence incomplete")


def profile_for(lid, lead, profile):
    p = receptionist.validate_profile(profile)
    require(p["tenant_id"] == fulfillment.tenant_for(lid)
            and p["industry"].lower() == lead["trade"].lower()
            and p["business"] == lead["name"] and lead["service"] in p["services"]
            and p["booking"] == p["transfer"] == "off", "profile binding or routing")
    return p


def preview(lid, profile, quote, receipt, result):
    """Inspect the actual candidate, including affirmative flags and the exact profile."""
    offline(result)
    expected = dict(fulfillment.receipt_template(quote, profile),
                    amount_cents=quote["setup_due_cents"], fixture_settled=True,
                    owner_signoff=True, customer_signoff=True)
    require(sales.fingerprint(expected) == sales.fingerprint(receipt), "fixture mismatch")
    require(result["status"] == "qa_only" and result["lead_id"] == quote["lead_id"] == lid
            and result["tenant_id"] == profile["tenant_id"]
            and result["profile_ref"] == expected["profile_ref"]
            and result["quote_ref"] == quote["ref"]
            and result["payment_verified"] is False and result["deployment_enabled"] is False
            and result["collected_cents"] == 0 and result["external_actions"] == []
            and result["manifest"] == receptionist.manifest(profile), "preview mismatch")
    manifest = result["manifest"]
    require(manifest["dispatch_enabled"] is False and manifest["demo_only"] is True
            and manifest["conversation_config"]["agent"]["prompt"]["tool_ids"] == [],
            "unsafe manifest")


def stage(db, lid, index, refs):
    """A local milestone needs prior evidence. Even legitimate receipts cannot mark won."""
    require(type(index) is int and 0 <= index <= 6, "unsupported milestone")
    current = db.execute("SELECT stage,quote_ref FROM opportunity WHERE lead=?", (lid,)).fetchone()
    previous, ref = current or (-1, None)
    require(index == previous + 1 and type(refs) is dict
            and set(refs) == set(crm.FLOW[index][2]), "milestone evidence")
    if index == 0:
        last = db.execute("SELECT result FROM journal WHERE lead=? AND kind='reply' "
                          "ORDER BY seq DESC LIMIT 1", (lid,)).fetchone()
        require(crm.read_lead(db, lid)[1] == "review_demo" and last
                and json.loads(last[0])["label"] == "demo", "current demo interest required")
    if index == 4:
        require(db.execute("SELECT 1 FROM proposals_ready WHERE lead=? AND ref=?",
                           (lid, refs["approved_quote"])).fetchone(), "unreviewed proposal")
    if index > 4:
        require(refs["approved_quote"] == ref, "proposal changed")
