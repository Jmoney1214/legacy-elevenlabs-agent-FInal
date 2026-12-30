import json
import sqlite3
import unittest

import funnel


A, B, C = ("a"*16, "b"*16, "c"*16)


class Fixture:
    """Use read-only SQL with synthetic rows. No database files or writes."""
    def __init__(self, rows):
        self.rows = rows

    def execute(self, sql, params):
        values = ",".join("(?,?,?)" for _ in self.rows)
        data = [v for lead, kind, row in self.rows for v in (lead, kind, json.dumps(row))]
        db = sqlite3.connect(":memory:")
        try:
            return db.execute("WITH leads(id) AS (VALUES (?),(?),(?)), "
                              "journal(lead,kind,result) AS (VALUES " + values + ") " + sql,
                              (A,B,C,*data,*params)).fetchall()
        finally:
            db.close()


class Funnel(unittest.TestCase):
    scheduled = (A, "stage", dict(stage="Demo scheduled",
                                  evidence=dict(agreement="ref", calendar_record="cal")))
    held = (A, "stage", dict(stage="Demo held", evidence=dict(attendance="ref", notes="doc")))

    def test_dedupe_and_scope(self):
        rows = [(A,"reply",dict(label="interested",state="manual_review")),
                (A,"reply",dict(label="demo",state="review_demo")),
                (A,"reply",dict(label="opt_out",state="suppressed")),
                (B,"reply",dict(label="interested",state="hold")),
                (B,"reply",dict(label="pricing",state="manual_review")),
                (C,"reply",dict(label="demo",state="review_demo")),
                self.scheduled, self.held, self.scheduled, self.held]
        result = funnel.summary(Fixture(rows),[A,A,B])
        self.assertEqual(result, dict(leads=2, positive_replies=1, demos_scheduled=1,
                                      demos_held=1, **funnel.financials(), external_actions=[]))

    def test_do_not_infer_payment(self):
        rows = [(A, "stage", dict(stage="Closed won")), (A, "payment_fixture", {"paid":True})]
        result = funnel.summary(Fixture(rows), [A, B])
        for key in funnel.financials():
            self.assertIsNone(result[key])
        self.assertEqual(result["leads"],2)
        self.assertEqual(funnel.summary(None, [])["positive_replies"],0)

    def test_fail_on_partial_or_missing_history(self):
        for rows,ids in (([self.held],[A]),([self.scheduled],["f"*16]),
                         ([(A,"stage",dict(stage="Demo scheduled"))],[A]),
                         ([self.scheduled],["invalid"]),([self.scheduled],A)):
            with self.assertRaises(ValueError):
                funnel.summary(Fixture(rows),ids)

    def test_verified_financials(self):
        result = funnel.financials(verified_paid_customers=2, collected_cents=45000,
                                   acquisition_cost_cents=1501, mrr_cents=30000,
                                   revenue_cents=30000, delivery_cost_cents=10000,
                                   opening_customers=8, churned_customers=1)
        self.assertEqual(result, dict(verified_paid_customers=2, collected_cents=45000,
                         mrr_cents=30000, cac_cents=751, margin_bps=6667, churn_bps=1250))
        self.assertEqual(funnel.financials(revenue_cents=100, delivery_cost_cents=102)["margin_bps"],-200)

    def test_unknown_bases(self):
        self.assertTrue(all(v is None for v in funnel.financials().values()))
        result = funnel.financials(verified_paid_customers=0, acquisition_cost_cents=70,
                                   revenue_cents=0, delivery_cost_cents=50,
                                   opening_customers=0, churned_customers=0)
        for key in ("churn_bps","margin_bps","cac_cents"):
            self.assertIsNone(result[key])
        self.assertEqual(result["verified_paid_customers"],0)

    def test_bad_aggregate(self):
        for value in (-1, 1.01, True, "0", 2**63):
            with self.assertRaises(ValueError):
                funnel.financials(mrr_cents=value)
        with self.assertRaises(ValueError):
            funnel.financials(opening_customers=1, churned_customers=2)
