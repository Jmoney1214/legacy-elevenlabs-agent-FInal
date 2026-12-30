"""Role 13. Compare two completed weeks of tenant-scoped aggregates offline.

Inputs are supplied by the operator. A count describes distinct calls affected,
so failures of different types can overlap. Issue counts are open at week end.
Signals prompt internal triage only. No subscriber or revenue outcome is inferred.
"""
from datetime import date
import re

COUNTS = {"calls", "failed_calls", "transfer_attempts", "failed_transfers",
          "open_issues", "critical_issues"}
RATES = (("failed_calls", "calls"), ("failed_transfers", "transfer_attempts"))


def _validate(row, tenant_id):
    if type(row) is not dict or row.keys() != COUNTS | {"tenant_id", "week_start"}:
        raise ValueError("Expected only weekly aggregates")
    if type(row["tenant_id"]) is not str or row["tenant_id"] != tenant_id:
        raise ValueError("Tenant mismatch")
    raw = row["week_start"]
    if type(raw) is not str:
        raise ValueError("Expected an ISO date")
    day = date.fromisoformat(raw)
    if day.isoformat() != raw or day.weekday() != 0:
        raise ValueError("Week must start on Monday in YYYY-MM-DD format")
    if any(type(row[k]) is not int or not 0 <= row[k] <= 100_000_000 for k in COUNTS):
        raise ValueError("Invalid count")
    if (row["failed_calls"] > row["calls"]
            or not row["failed_transfers"] <= row["transfer_attempts"] <= row["calls"]
            or row["critical_issues"] > row["open_issues"]):
        raise ValueError("Count exceeds its population")
    return day


def assess(tenant_id, snapshots):
    """Give an internal action and evidence, preserving unknown denominators."""
    if type(tenant_id) is not str or not re.fullmatch(r"[a-z][a-z0-9_-]{1,47}", tenant_id):
        raise ValueError("Invalid tenant slug")
    if type(snapshots) is not list or len(snapshots) != 2:
        raise ValueError("Expected two weekly snapshots")
    start, end = [_validate(row, tenant_id) for row in snapshots]
    if (end - start).days != 7:
        raise ValueError("Supply consecutive weeks in chronological order")
    old, new = snapshots
    issues = [k for k in ("critical_issues", "open_issues", "failed_calls", "failed_transfers")
              if new[k]]
    signals = []
    unknowns = ["renewal_intent", "customer_satisfaction", "causes"]
    if new["open_issues"] > old["open_issues"]:
        signals.append("growing_backlog")
    if new["critical_issues"]:
        signals.append("critical_issue_open")
    if new["calls"] < old["calls"]:
        signals.append("lower_usage")
    for failed, total in RATES:
        if not old[total] or not new[total]:
            unknowns.append(failed + "_rate_trend")
        elif new[failed] * old[total] > old[failed] * new[total]:
            signals.append(failed + "_rate_increased")
    if new["critical_issues"] or any(
        new[failed] == new[total] > 0 for failed, total in RATES
    ):
        status, action = "escalate", "Review incident severity and routing with internal QA now."
    elif not new["calls"]:
        status, action = "review", "Check reporting coverage and routing before interpreting zero calls."
    elif issues or signals:
        status, action = "review", "Review the flagged counts and assign an internal investigation."
    else:
        status, action = "monitor", "Compare the next completed week."
    return dict(tenant_id=tenant_id, use="internal_only", status=status, issues=issues,
                retention_signals=signals, next=action, unknowns=unknowns, previous=old.copy(),
                current=new.copy(), external_actions=[], send_enabled=False)


def example(tenant_id):
    """Synthetic aggregate fixture, independent of production telemetry."""
    return [dict(tenant_id=tenant_id, week_start=day, calls=20, failed_calls=0,
                 transfer_attempts=5, failed_transfers=0, open_issues=0, critical_issues=0)
            for day in ("2026-12-14", "2026-12-21")]
