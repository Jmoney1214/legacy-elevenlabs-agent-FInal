"""Single-operator, private connector handoffs for architecture.Workbench.

The host selects trusted accounts, existing incoming messages, complete calendar
reads and reduced sandbox evidence. No inbox scan, approved outbound ledger,
scheduler, account credentials, transport or CRM write is exposed here.
Receipts retain fingerprints and fixed labels only. A replay always rechecks
current conditions. A changed verdict creates another receipt for review.
"""
from datetime import datetime
import sqlite3
import uuid

import availability
import engagement
import inbound
import oversight
import sales
import settlement


INVALID = (TypeError, KeyError, AttributeError, ValueError, RecursionError, OverflowError, sqlite3.Error)


def _now():
    return datetime.now(engagement.ET)


def _event(obj):
    mid = obj.get("id") if type(obj) is dict else None
    return mid if type(mid) is str and mid.strip() else uuid.uuid4().hex


def _receipt(work, source, identity, status, reason, *, slots=None, replay=False):
    ref = None
    try:
        if work.db.in_transaction:
            raise ValueError("another transaction")
        key = sales.fingerprint([source, identity])
        ref = sales.fingerprint([key, status, reason, slots])
        with work.db:
            work.db.execute("""CREATE TABLE IF NOT EXISTS review_receipts_v1(
                ref TEXT PRIMARY KEY, source TEXT, event_ref TEXT,
                status TEXT, reason TEXT, created TEXT DEFAULT CURRENT_TIMESTAMP)""")
            row = work.db.execute("""INSERT INTO review_receipts_v1(ref,source,event_ref,status,reason)
                VALUES(?,?,?,?,?) ON CONFLICT(ref) DO NOTHING""", (ref,source,key,status,reason))
            replay = replay or row.rowcount == 0
    except INVALID:
        status, reason, ref = "hold", "receipt_unavailable", None
    preview = None
    if status == "hold":
        preview = f"Internal review required · {source} · {reason} · {(ref or 'unlogged')[:12]}"
    result = dict(use="internal_only", status=status, reason=reason, receipt=ref,
                  replay=replay, slack_preview=preview, external_actions=[], send_enabled=False)
    if source == "calendar":
        result.update(booked=False, tentative=slots if status == "tentative" else [])
    if source == "stripe":
        result.update(payment_verified=False, deployment_enabled=False, collected_cents=0)
    return result


def mail(work, *, provider, mailbox, message):
    """Honor recognized refusals first. All other mail waits for manual review."""
    source = provider if provider in ("gmail", "outlook") else "mail"
    try:
        if work.db.in_transaction:
            raise ValueError("another transaction")
        result = inbound.ingest(work.team, provider, mailbox, message)
        status, reason = ("suppressed", "refusal") if result["state"] == "suppressed" else (
            "hold", "quarantine")
    except INVALID:
        status, reason = "hold", "check_suppression"
    account = mailbox.strip().lower() if type(mailbox) is str else ""
    return _receipt(work, source, [account, _event(message)], status, reason)


def times(work, *, lead_id, snapshot):
    """Use a trusted current clock. Tentative slots are never invitations."""
    identity = [lead_id, snapshot]
    try:
        now = _now()
        if work.db.in_transaction or work.day != now.date().isoformat():
            raise ValueError("refresh workspace")
        instant = now.isoformat()
        busy = availability.intervals(snapshot, instant)
        options = work.times(lead_id, instant, busy)
        oversight.offline(options)
        slots = options["tentative"]
        if (options["booked"] is not False or not slots
                or slots != availability.suggest(snapshot, instant)["tentative"]):
            raise ValueError("no matching availability")
    except INVALID:
        return _receipt(work, "calendar", identity, "hold", "recheck_lead_and_calendars")
    return _receipt(work, "calendar", identity, "tentative", "review_slots", slots=slots)


def payment(work, *, account, lead_id, quote, event, intent):
    """Only review a pending, audited local quote. Never advance the opportunity."""
    identity = [account, lead_id, _event(event)]
    try:
        if work.db.in_transaction:
            raise ValueError("another transaction")
        report = oversight.evidence(work.db, lead_id, work.day)
        work._previous(report, 7)
        row = work.db.execute(
            "SELECT stage,quote_ref FROM opportunity WHERE lead=?", (lead_id,)).fetchone()
        if not row or row[0] != 6 or row[1] != quote["ref"]:
            raise ValueError("wrong milestone")
        result = settlement.review(work.db, account=account, lead_id=lead_id, quote=quote,
                                   event=event, intent=intent)
        oversight.offline(result)
        if result["status"] in {"sandbox_match", "replay"}:
            return _receipt(work, "stripe", identity, "sandbox_match", "review_only",
                            replay=result["status"] == "replay")
        return _receipt(work, "stripe", identity, "hold", "reconcile_sandbox")
    except INVALID:
        return _receipt(work, "stripe", identity, "hold", "check_pending_quote")
