"""Sandbox-only Stripe evidence comparison for internal review.

Use reduced fields as shown in test_settlement.sample. Supply account from a
trusted sandbox configuration. In both projections, account identifies the
authenticated source account (check any Connect event.account before projecting).
The event contains a PaymentIntent snapshot with the latest_charge ID. The
separate, current PaymentIntent projection expands latest_charge. Never pass
full payloads, secrets or customer records. Neither projection proves origin.
No webhook, API client, payment authorization, cash entry or fulfillment here.
"""
import re
import sqlite3

import fulfillment


PI_KEYS = {"object", "id", "livemode", "status", "amount", "amount_received",
           "currency", "metadata", "latest_charge"}
CHARGE_KEYS = {"object", "id", "livemode", "payment_intent", "amount", "amount_captured",
               "currency", "amount_refunded", "refunded", "disputed", "captured", "paid",
               "status"}


def _result(status, reason):
    return dict(status=status, reason=reason, use="internal_only", payment_verified=False,
                collected_cents=0, deployment_enabled=False, external_actions=[])


def _check(ok):
    if not ok:
        raise ValueError("inconsistent sandbox evidence")


def _shape(obj, keys):
    _check(type(obj) is dict and obj.keys() == keys)


def _id(value, prefix):
    _check(type(value) is str and re.fullmatch(prefix + r"_[a-zA-Z0-9]{3,96}", value))
    return value


def _match(account, q, event, intent):
    _id(account, "acct")
    _shape(event, {"id", "object", "type", "account", "livemode", "data"})
    _check(event["account"] == account and event["livemode"] is False
           and event["object"] == "event" and event["type"] == "payment_intent.succeeded")
    _shape(event["data"], {"object"})
    snapshot = event["data"]["object"]
    _shape(snapshot, PI_KEYS)
    _shape(intent, PI_KEYS | {"account"})
    _check(intent["account"] == account)
    pi = _id(intent["id"], "pi")
    ch = _id(snapshot["latest_charge"], "ch")
    amount = q["setup_due_cents"]
    expected = dict(object="payment_intent", id=pi, livemode=False, status="succeeded",
                    amount=amount, amount_received=amount, currency="usd", latest_charge=ch,
                    metadata=dict(lead_id=q["lead_id"], tenant_id=q["tenant_id"], quote_ref=q["ref"]))
    charge = intent["latest_charge"]
    _shape(charge, CHARGE_KEYS)
    expected_charge = dict(object="charge", id=ch, livemode=False, payment_intent=pi,
                           amount=amount, amount_captured=amount, amount_refunded=0, currency="usd",
                           refunded=False, disputed=False, captured=True, paid=True, status="succeeded")
    # Canonical JSON distinguishes booleans, floats and integer cents.
    digest = fulfillment._digest
    _check(digest(snapshot) == digest(expected))
    _check(digest(intent) == digest(dict(expected, account=account, latest_charge=expected_charge)))
    return account, _id(event["id"], "evt"), pi, ch, q["ref"]


def review(db, *, account, lead_id, quote, event, intent):
    """Compare two sandbox snapshots against a reviewed setup quote.

    The dedicated local SQLite journal reserves each event, intent, charge and
    quote once. Always compare current evidence before identifying a replay.
    A later hold supersedes any historical match for operator review.
    """
    try:
        q = fulfillment._checked_quote(lead_id, quote)
    except (ValueError, TypeError, KeyError, RecursionError, OverflowError):
        return _result("hold", "invalid_or_mismatched_evidence")
    try:
        if db.in_transaction:
            return _result("hold", "journal_busy")
        with db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("""CREATE TABLE IF NOT EXISTS sandbox_matches_v1(
                account TEXT NOT NULL, event TEXT NOT NULL, intent TEXT NOT NULL,
                charge TEXT NOT NULL, quote TEXT NOT NULL UNIQUE,
                PRIMARY KEY(account,event), UNIQUE(account,intent), UNIQUE(account,charge))""")
            db.execute("""CREATE TABLE IF NOT EXISTS sandbox_holds_v1(
                quote TEXT PRIMARY KEY, reason TEXT NOT NULL)""")
            hold = db.execute("SELECT reason FROM sandbox_holds_v1 WHERE quote=?", (q["ref"],)).fetchone()
            if hold:
                return _result("hold", hold[0])
            try:
                row = _match(account, q, event, intent)
            except (ValueError, TypeError, KeyError, RecursionError, OverflowError):
                db.execute("INSERT INTO sandbox_holds_v1 VALUES (?,?)",
                           (q["ref"], "invalid_or_mismatched_evidence"))
                return _result("hold", "invalid_or_mismatched_evidence")
            cursor = db.execute("INSERT INTO sandbox_matches_v1 VALUES(?,?,?,?,?) ON CONFLICT DO NOTHING",
                                row)
            if cursor.rowcount == 1:
                return _result("sandbox_match", "review_only")
            prior = db.execute("""SELECT 1 FROM sandbox_matches_v1
                WHERE account=? AND event=? AND intent=? AND charge=? AND quote=?""", row).fetchone()
            if prior:
                return _result("replay", "already_reviewed")
            # Quarantine both sides of a collision. Never clear a dispute on a
            # stale clean snapshot. A human must reconcile outside this journal.
            db.execute("INSERT INTO sandbox_holds_v1 VALUES (?,?)", (q["ref"], "conflicting_reference"))
            db.execute("""INSERT OR IGNORE INTO sandbox_holds_v1
                SELECT quote,'conflicting_reference' FROM sandbox_matches_v1
                WHERE account=? AND (event=? OR intent=? OR charge=?)""", row[:4])
            return _result("hold", "conflicting_reference")
    except sqlite3.Error:
        return _result("hold", "journal_unavailable")
