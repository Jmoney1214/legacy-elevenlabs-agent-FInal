"""Fictional projections. No network, provider credentials or real accounts."""
from copy import deepcopy
import sqlite3
import unittest

import fulfillment
import settlement


def sample():
    account = "acct_fictional"
    lead_id, terms, _, _ = fulfillment.example()
    quote = fulfillment.quote(lead_id, terms)
    pi = dict(id="pi_alpha", object="payment_intent", livemode=False, currency="usd",
              status="succeeded", amount=10000, amount_received=10000, latest_charge="ch_beta",
              metadata=dict(lead_id=lead_id, tenant_id=quote["tenant_id"], quote_ref=quote["ref"]))
    event = dict(object="event", id="evt_gamma", type="payment_intent.succeeded",
                 account=account, livemode=False, data={"object":pi})
    charge = dict(id="ch_beta", object="charge", livemode=False, payment_intent="pi_alpha",
                  amount=10000, amount_captured=10000, amount_refunded=0, refunded=False,
                  currency="usd", paid=True, captured=True, disputed=False, status="succeeded")
    intent = dict(deepcopy(pi), account=account, latest_charge=charge)
    return dict(account=account, lead_id=lead_id, quote=quote, event=event, intent=intent)


class SettlementTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)

    def ledger_counts(self, matches, holds):
        self.assertEqual(self.db.execute("SELECT count(*) FROM sandbox_matches_v1").fetchone(), (matches,))
        self.assertEqual(self.db.execute("SELECT count(*) FROM sandbox_holds_v1").fetchone(), (holds,))

    def test_dispute_survives_reopen(self):
        from tempfile import TemporaryDirectory
        with TemporaryDirectory() as folder:
            path = folder + "/journal.sqlite"
            self.db = sqlite3.connect(path)
            self.expect(sample(), "sandbox_match")
            changed = sample()
            changed["intent"]["latest_charge"]["disputed"] = True
            self.expect(changed, "hold")
            self.db.close()
            self.db = sqlite3.connect(path)
            self.addCleanup(self.db.close)
            self.expect(sample(), "hold")
            self.ledger_counts(1, 1)

    def expect(self, args, status):
        result = settlement.review(self.db, **args)
        self.assertEqual(result["status"], status, result)
        self.assertIs(result["payment_verified"], False)
        self.assertIs(result["deployment_enabled"], False)
        self.assertEqual(result["collected_cents"], 0)
        self.assertEqual(result["external_actions"], [])
        return result["reason"]

    def test_replay_and_duplicate_objects(self):
        self.expect(sample(), "sandbox_match")
        self.expect(sample(), "replay")
        second = sample()
        second["event"]["id"] = "evt_duplicate"
        self.assertEqual(self.expect(second, "hold"), "conflicting_reference")
        self.ledger_counts(1, 1)

    def test_event_collision_or_different_payment_for_same_quote(self):
        self.expect(sample(), "sandbox_match")
        args = sample()
        args["event"]["data"]["object"].update(id="pi_other",latest_charge="ch_other")
        args["intent"]["id"] = "pi_other"
        args["intent"]["latest_charge"].update(payment_intent="pi_other",id="ch_other")
        self.assertEqual(self.expect(args, "hold"), "conflicting_reference")
        args["event"]["id"] = "evt_other"
        self.assertEqual(self.expect(args, "hold"), "conflicting_reference")
        self.ledger_counts(1, 1)

    def fresh(self):
        # Each adverse projection must be independently checked, never masked by a prior hold.
        self.db.close()
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)

    def test_wrong_account_currency_event_and_mode(self):
        for field in ("event", "intent"):
            for change in ({"account":"acct_elsewhere"},{"livemode":True},{"livemode":0}):
                self.fresh()
                args = sample()
                args[field].update(change)
                self.expect(args, "hold")
        for change in ({"type":"payment_intent.processing"}, {"id":"evt_bad/path"},
                       {"data":None}, {"customer":"unexpected"}):
            self.fresh()
            args = sample()
            args["event"].update(change)
            self.expect(args, "hold")
        self.expect(dict(sample(),account="acct_elsewhere"),"hold")

    def test_tampered_quote_or_mismatched_snapshot(self):
        for change in ({"amount":9000}, {"amount_received":1}, {"amount_received":10000.0},
                       {"currency":"eur"}, {"status":"requires_capture"}, {"metadata":{}},
                       {"livemode":True}, {"id":"pi_wrong"}, {"latest_charge":None}):
            for key in ("event", "intent"):
                self.fresh()
                args = sample()
                target = args[key] if key == "intent" else args["event"]["data"]["object"]
                target.update(change)
                self.expect(args, "hold")
        args = sample()
        args["quote"]["setup_due_cents"] = 1
        self.expect(args, "hold")
        self.expect(dict(sample(), lead_id="fixture-other"),"hold")
        self.ledger_counts(0, 1)

    def test_refund_dispute_and_capture_checked_even_on_replay(self):
        self.expect(sample(), "sandbox_match")
        for change in ({"amount_refunded":1}, {"amount_refunded":False}, {"refunded":True},
                       {"disputed":True}, {"amount_captured":9000}, {"paid":False},
                       {"captured":False}, {"status":"pending"}, {"payment_intent":"pi_other"},
                       {"id":"ch_elsewhere"}, {"livemode":True}):
            self.fresh()
            self.expect(sample(), "sandbox_match")
            args = sample()
            args["intent"]["latest_charge"].update(change)
            self.expect(args, "hold")
        self.ledger_counts(1, 1)

    def test_storage_failure_and_transaction_boundaries(self):
        self.db.execute("BEGIN")
        self.assertEqual(self.expect(sample(), "hold"), "journal_busy")
        self.assertTrue(self.db.in_transaction)
        self.db.rollback()
        self.db.execute("PRAGMA query_only=ON")
        self.assertEqual(self.expect(sample(), "hold"), "journal_unavailable")
