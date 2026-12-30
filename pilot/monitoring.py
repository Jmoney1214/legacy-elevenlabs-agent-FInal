"""Internal weekly monitoring. Read only aggregate snapshots supplied by a trusted operator."""
from datetime import date, timedelta
from fractions import Fraction
import re

import success

EXTRA = {"qualified", "won", "cost_cents", "p95_latency_ms"}
FIELDS = EXTRA | success.COUNTS | {"tenant_id", "week_start"}


def _metric(old, new, smaller=True):
    comparable = None not in (old, new)
    flag = "unknown"
    if comparable:
        flag = "stable" if old == new else "worse" if (new > old) == smaller else "better"

    def show(value):
        return round(float(value), 5) if value is not None else None

    return dict(baseline=show(old), current=show(new), delta=show(new - old) if comparable else None,
                trend=flag)


def _rate(row, count, total):
    return Fraction(row[count], row[total]) if row[total] and row[count] is not None else None


def compare(tenant, rows, *, as_of, budget_cents=0):
    """Compare the two most recent completed local Monday weeks and hold on unknowns."""
    if (type(tenant) is not str or not re.fullmatch("[a-z][a-z0-9_-]{1,47}", tenant)
            or type(as_of) is not date or type(budget_cents) is not int or not 0 <= budget_cents <= 10**12
            or type(rows) is not list or len(rows) != 2):
        raise ValueError("Expected one operator-selected tenant and two completed weeks")
    base = []
    for r in rows:
        if type(r) is not dict or set(r) != FIELDS:
            raise ValueError("Invalid weekly projection")
        for k in EXTRA:
            if r[k] is None and k in ("p95_latency_ms", "cost_cents"):
                continue
            if type(r[k]) is not int or not 0 <= r[k] <= 10**12:
                raise ValueError("Use nonnegative integers or explicit unknowns for cost and latency")
        if r["won"] > r["qualified"] or (r["p95_latency_ms"] is not None
                                          and (not r["calls"] or r["p95_latency_ms"] == 0)):
            raise ValueError("Inconsistent weekly cohort or latency")
        base.append({k: r[k] for k in FIELDS - EXTRA})
    review = success.assess(tenant, base)
    old, new = rows
    if date.fromisoformat(new["week_start"]) != as_of - timedelta(days=as_of.weekday() + 7):
        raise ValueError("Stale or incomplete comparison window")
    metrics = {
        "conversion": _metric(*(_rate(r, "won", "qualified") for r in rows), smaller=False),
        "cost_cents": _metric(*(r["cost_cents"] for r in rows)),
        "cost_per_call_cents": _metric(*(_rate(r, "cost_cents", "calls") for r in rows)),
        "p95_latency_ms": _metric(*(r["p95_latency_ms"] for r in rows)),
        "failure_rate": _metric(*(_rate(r, "failed_calls", "calls") for r in rows)),
        "transfer_failure_rate": _metric(*(_rate(r, "failed_transfers", "transfer_attempts") for r in rows)),
    }
    unknown = [name for name, v in metrics.items() if v["trend"] == "unknown"]
    worse = [name for name, v in metrics.items() if v["trend"] == "worse"]
    pause = new["cost_cents"] is None or new["cost_cents"] > budget_cents
    decision = ("escalate" if review["status"] == "escalate" else "pause" if pause
                else "review" if unknown or worse or review["status"] != "monitor" else "monitor")
    return dict(weeks=[old["week_start"], new["week_start"]], metrics=metrics, worsened=worse,
                unknown=unknown, issue_signals=review["retention_signals"], spending_paused=pause,
                issues=review["issues"], decision=decision, deployment_enabled=False, external_actions=[])


def example():
    return [dict(r, qualified=10, won=2, cost_cents=0, p95_latency_ms=600) for r in success.example("sample")]
