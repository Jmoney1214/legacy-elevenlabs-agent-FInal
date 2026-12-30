"""Build reference-only staging records from a trusted SQLite pilot. No connections."""
import json
import re

import fulfillment
import sales


def task_rows(db, lead_id):
    """Redact task outputs. Bind each run to its own original research and verification."""
    if not re.fullmatch("[a-f0-9]{16}", lead_id):
        raise ValueError("invalid lead")
    tenant = fulfillment.tenant_for(lead_id)
    groups = {}
    for run, role, raw in db.execute(
        "SELECT run,role,detail FROM tasks WHERE id=? ORDER BY run,role", (lead_id,)
    ):
        task = json.loads(raw)
        parent = run + "/" + lead_id
        if (not re.fullmatch("[a-f0-9]{16}", run) or role not in sales.ROLES
                or task["task_id"] != parent + "/" + role or task["parent"] != parent
                or task["lead_id"] != lead_id or task["dependencies"] != sales.ROLES[role][1]
                or task["status"] != "completed" or task["budget_usd"] != 0
                or task["allowed"] != ["local_evidence"] or type(task["batch_retries"]) is not int
                or not 0 <= task["batch_retries"] <= 2):
            raise ValueError("invalid task scope")
        groups.setdefault(run, {})[role] = task
    rows = []
    for tasks in groups.values():
        if set(tasks) != set(sales.ROLES):
            raise ValueError("incomplete research run")
        evidence = sales.fingerprint([tasks[k]["output"] for k in ("research", "verification")])
        for role in sales.ROLES:
            t = tasks[role]
            rows.append(dict(tenant_id=tenant, lead_id=lead_id, task_id=t["task_id"],
                             parent_id=t["parent"], role=role, dependencies=t["dependencies"],
                             status=t["status"], retry_count=t["batch_retries"], budget_cents=0,
                             evidence_ref=evidence, result_ref=sales.fingerprint(t["output"])))
    return rows


def event(lead_id, source_key, kind, evidence, result, cost_cents=0):
    """Use a stable source namespace + event ID. Changed outcomes must conflict on replay."""
    if not re.fullmatch("[a-f0-9]{16}", lead_id) or not isinstance(source_key, str) or not source_key.strip():
        raise ValueError("invalid event identity")
    if type(cost_cents) is not int or not 0 <= cost_cents <= 9007199254740991 or (kind != "cost" and cost_cents):
        raise ValueError("invalid cost")
    return dict(tenant_id=fulfillment.tenant_for(lead_id), lead_id=lead_id,
                event_id=sales.fingerprint([lead_id, source_key]), kind=kind,
                evidence_ref=sales.fingerprint(evidence), result_ref=sales.fingerprint(result),
                cost_cents=cost_cents)
