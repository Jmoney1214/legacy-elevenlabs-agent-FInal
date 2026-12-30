"""Read-only cohort reporting. Journal milestones are local records, never settlement."""
import json
import re

import crm


def _rounded(numerator, denominator):
    """Round to nearest integer, with ties away from zero. Missing bases stay unknown."""
    if numerator is None or not denominator:
        return None
    return (-1 if numerator < 0 else 1) * ((2 * abs(numerator) + denominator) // (2 * denominator))


def financials(*, verified_paid_customers=None, collected_cents=None, mrr_cents=None,
               acquisition_cost_cents=None, revenue_cents=None, delivery_cost_cents=None,
               opening_customers=None, churned_customers=None):
    """One vetted reporting period, one currency. The caller verifies the source.

    Count distinct newly paid customers for CAC. Use net cash receipts for collected
    cash, ending recurring service value for MRR, recognized revenue and matching
    direct costs for gross margin. Count losses from the opening cohort only.
    No draft, payment-pending stage or synthetic event supplies an actual amount.
    """
    for key, value in locals().copy().items():
        if value is not None and (type(value) is not int or not 0 <= value < 2**63):
            raise ValueError("Expected nonnegative integer or unknown for " + key)
    if (opening_customers is not None and churned_customers is not None
            and churned_customers > opening_customers):
        raise ValueError("Churn exceeds opening cohort")
    margin = None if revenue_cents is None or delivery_cost_cents is None else (
        revenue_cents - delivery_cost_cents) * 10000
    losses = None if churned_customers is None else churned_customers * 10000
    return dict(verified_paid_customers=verified_paid_customers, collected_cents=collected_cents,
                mrr_cents=mrr_cents, cac_cents=_rounded(acquisition_cost_cents, verified_paid_customers),
                margin_bps=_rounded(margin, revenue_cents), churn_bps=_rounded(losses, opening_customers))


def summary(db, lead_ids):
    """Count each lead once per historical milestone in this private pilot.

    Only current journal schemas are accepted. Later opt-outs do not erase earlier
    interest. This history cannot authorize contact. Pricing questions alone are
    ambiguous. Use financials separately with independently confirmed aggregates.
    """
    if isinstance(lead_ids, (str, bytes)):
        raise ValueError("Provide a collection of lead IDs")
    ids = set(lead_ids)
    if len(ids) > 50 or any(type(k) is not str or not re.fullmatch("[a-f0-9]{16}", k) for k in ids):
        raise ValueError("Use up to 50 canonical lead IDs")
    found, positive, scheduled, held = set(), set(), set(), set()
    if ids:
        marks = ",".join("?" for _ in ids)
        rows = db.execute(
            "SELECT l.id,j.kind,j.result FROM leads AS l LEFT JOIN journal AS j "
            "ON j.lead=l.id AND j.kind IN ('reply','stage') WHERE l.id IN (" + marks + ")",
            tuple(sorted(ids)))
        for lid, kind, raw in rows:
            found.add(lid)
            if kind is None:
                continue
            result = json.loads(raw)
            if type(result) is not dict:
                raise ValueError("Malformed journal result")
            if kind == "reply":
                if (result.get("label"), result.get("state")) in (
                        ("interested", "manual_review"), ("demo", "review_demo")):
                    positive.add(lid)
            elif kind == "stage":
                for index, bucket in ((2, scheduled), (3, held)):
                    name, _, needed, _ = crm.FLOW[index]
                    if result.get("stage") != name:
                        continue
                    refs = result.get("evidence")
                    if (type(refs) is not dict or set(refs) != set(needed)
                            or not all(type(v) is str and re.fullmatch("[A-Za-z0-9_-]{3,96}", v)
                                       for v in refs.values())):
                        raise ValueError("Missing demo evidence")
                    bucket.add(lid)
    if found != ids or not held <= scheduled:
        raise ValueError("Missing lead or incomplete demo history")
    return dict(leads=len(found), positive_replies=len(positive), demos_scheduled=len(scheduled),
                demos_held=len(held), **financials(), external_actions=[])
