"""Internal-only closing and onboarding rehearsal. All amounts are USD cents.

Use fully loaded costs for setup, monthly overhead (including support) and
each billable minute. Apply the margin floor independently to setup, the
included allowance and every additional minute. The hard cap is the total
per month including overage. The setup fee alone is due in the fixture.

The references below detect stale inputs. They cannot establish identity,
consent, authorization or receipt of funds. Real transactions are unsupported.
"""
from __future__ import annotations

import hashlib
import json
import re

from receptionist import load_profile, manifest, validate_profile

PACKAGES = ("starter", "professional", "premium")
MONEY = ("setup_cents", "monthly_cents", "overage_cents_per_minute",
         "setup_cost_cents", "fixed_monthly_cost_cents", "cost_per_minute_cents")
USAGE = ("included_minutes", "hard_cap_minutes")


def terms_template():
    """No suggested selling prices or provider cost assumptions."""
    return {"package": None, "currency": "USD", **dict.fromkeys(MONEY + USAGE),
            "min_margin_bps": None, "economics_reviewed": False}


def _digest(obj):
    try:
        raw = json.dumps(obj, sort_keys=True, separators=(",", ":"), allow_nan=False)
    except (TypeError, ValueError) as exc:
        raise ValueError("Use JSON-compatible fields") from exc
    return hashlib.sha256(raw.encode()).hexdigest()


def tenant_for(lead_id):
    """Return a stable slug derived from an opaque lead key, never a name or phone."""
    if not isinstance(lead_id, str) or not re.fullmatch(r"[a-f0-9]{16}|fixture-[a-z0-9_-]{1,24}", lead_id):
        raise ValueError("Use a sales pipeline ID or a fictional fixture- ID")
    # Alphabetic encoding stays within the factory's anti-phone and token checks.
    return "qa-" + _digest(["qa-tenant-v1", lead_id])[:24].translate(
        str.maketrans("0123456789abcdef", "abcdefghijklmnop"))


def _integer(value, name, minimum=1, maximum=100_000_000):
    if type(value) is not int or not minimum <= value <= maximum:
        raise ValueError("Check integer range for " + name)


def _usd(cents):
    return f"${cents // 100:,}.{cents % 100:02d}"


def quote(lead_id, terms):
    """Build a version-bound internal worksheet. Never starts a checkout."""
    tenant = tenant_for(lead_id)
    if type(terms) is not dict or terms.keys() != terms_template().keys():
        raise ValueError("Use the exact terms template")
    t = dict(terms)
    if t["currency"] != "USD" or t["package"] not in PACKAGES:
        raise ValueError("Check package and currency")
    if type(t["economics_reviewed"]) is not bool:
        raise ValueError("Review flag must be boolean")
    for field in MONEY:
        _integer(t[field], field, minimum=0 if field in ("setup_cost_cents", "fixed_monthly_cost_cents") else 1)
    for field in USAGE:
        _integer(t[field], field, maximum=1_000_000)
    _integer(t["min_margin_bps"], "min_margin_bps", maximum=10_000)
    included, cap = t["included_minutes"], t["hard_cap_minutes"]
    if cap < included:
        raise ValueError("Hard cap cannot be below included usage")
    setup, monthly = t["setup_cents"], t["monthly_cents"]
    rate, cost = t["overage_cents_per_minute"], t["cost_per_minute_cents"]
    base = t["fixed_monthly_cost_cents"]
    cap_price = monthly + (cap - included) * rate
    components = {
        "setup": (setup, t["setup_cost_cents"]),
        "included_month": (monthly, base + included * cost),
        "at_cap": (cap_price, base + cap * cost),
    }
    if cap > included:
        components["extra_minute"] = (rate, cost)
    margins = {
        key: {"price_cents": price, "cost_cents": expense,
              "net_cents": price - expense, "margin_bps": (price - expense) * 10000 // price}
        for key, (price, expense) in components.items()
    }
    failures = [key for key, row in margins.items() if row["margin_bps"] < t["min_margin_bps"]]
    status = "margin_hold" if failures else ("draft_only" if t["economics_reviewed"] else "cost_review")
    body = {"version": 1, "use": "internal_only", "lead_id": lead_id, "tenant_id": tenant,
            "currency": "USD", "terms": t, "setup_due_cents": setup, "margins": margins,
            "holds": failures, "status": status, "external_actions": [], "send_enabled": False}
    ref = _digest(body)
    draft = None
    if status == "draft_only":
        limits = (f"{_usd(rate)} per additional minute up to {cap:,} total minutes per month."
                  if cap > included else "No overage permitted.")
        draft = (f"Internal draft only. Subject to written approval of the {t['package']} scope, "
                 f"request {_usd(setup)} for setup only. Proposed monthly service after activation "
                 f"costs {_usd(monthly)} for {included:,} included minutes. {limits} "
                 f"Pause at the cap pending review. Reference {ref}.")
    return {**body, "ref": ref, "payment_request_draft": draft}


def _checked_quote(lead_id, supplied):
    if type(supplied) is not dict:
        raise ValueError("Expected a quote")
    expected = quote(lead_id, supplied.get("terms"))
    if _digest(supplied) != _digest(expected):
        raise ValueError("Quote mismatch. Recalculate and review the current terms.")
    if expected["status"] != "draft_only":
        raise ValueError("Resolve cost and margin holds before rehearsal")
    return expected


def _profile(q, profile):
    p = validate_profile(profile)
    if p["tenant_id"] != q["tenant_id"]:
        raise ValueError("Wrong tenant for lead")
    if q["terms"]["package"] == "starter" and (p["booking"] != "off" or p["transfer"] != "off"):
        raise ValueError("Starter only includes answering, FAQs and callback capture")
    return p


def receipt_template(quote, profile):
    """Blank, unapproved fixture mapped to the exact quote and reviewed business profile."""
    q = _checked_quote(quote.get("lead_id") if type(quote) is dict else None, quote)
    p = _profile(q, profile)
    return {"source": "offline_fixture", "lead_id": q["lead_id"], "tenant_id": p["tenant_id"],
            "quote_ref": q["ref"], "profile_ref": _digest(p), "currency": "USD",
            "amount_cents": None, "fixture_settled": False, "owner_signoff": False,
            "customer_signoff": False}


def onboarding(lead_id, quote, receipt, profile):
    """Validate a synthetic payment fixture and return an isolated QA preview only."""
    q = _checked_quote(lead_id, quote)
    p = _profile(q, profile)
    expected = receipt_template(q, p)
    expected.update(amount_cents=q["setup_due_cents"], fixture_settled=True,
                    owner_signoff=True, customer_signoff=True)
    if type(receipt) is not dict or _digest(receipt) != _digest(expected):
        raise ValueError("Incomplete or mismatched fixture, scope or signoff")
    preview = manifest(p)
    if (preview.get("tenant_id") != q["tenant_id"] or preview.get("dispatch_enabled") is not False
            or preview.get("demo_only") is not True
            or preview["conversation_config"]["agent"]["prompt"]["tool_ids"] != []):
        raise ValueError("Unsafe demo export")
    return {"status": "qa_only", "lead_id": lead_id, "tenant_id": p["tenant_id"],
            "quote_ref": q["ref"], "profile_ref": expected["profile_ref"],
            "review_ref": _digest(["qa-v1", expected, preview]), "manifest": preview,
            "payment_verified": False, "collected_cents": 0, "deployment_enabled": False,
            "external_actions": []}


def example():
    """Invented numbers to test arithmetic only. Never use as actual pricing."""
    lead_id = "fixture-orchid"
    terms = dict(terms_template(), package="starter", setup_cents=10000, monthly_cents=6000,
                 included_minutes=100, hard_cap_minutes=160, overage_cents_per_minute=30,
                 cost_per_minute_cents=12, fixed_monthly_cost_cents=1500, setup_cost_cents=5000,
                 min_margin_bps=3000, economics_reviewed=True)
    profile = dict(load_profile("hvac"), tenant_id=tenant_for(lead_id), booking="off", transfer="off")
    q = quote(lead_id, terms)
    receipt = dict(receipt_template(q, profile), amount_cents=q["setup_due_cents"],
                   fixture_settled=True, owner_signoff=True, customer_signoff=True)
    return lead_id, terms, receipt, profile
