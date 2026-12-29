import json
import unittest
from datetime import date, timedelta
from unittest.mock import patch

import discovery
import sales

TODAY = "2026-12-29"


def fixture(**overrides):
    row = dict(name="Fictional Air", city="Sanford", state="FL", trade="HVAC",
               phone="(407) 555-0142", source="https://www.fictional.example/contact",
               service="AC repair", checked=TODAY, after_hours=True, call_cta=True,
               evidence="24/7 emergency service")
    return {**row, **overrides}


class DiscoveryChecks(unittest.TestCase):
    def setUp(self):
        self.db = sales.open_store(":memory:")
        self.addCleanup(self.db.close)

    def batch(self, *rows):
        return discovery.ingest(self.db, list(rows), TODAY)

    def test_rotation(self):
        cycle = []
        for n in range(len(discovery.TOWNS)):
            today = (date.fromisoformat(TODAY) + timedelta(days=n)).isoformat()
            brief = discovery.briefs(today)
            self.assertEqual({b["trade"] for b in brief},set(discovery.TRADES))
            cycle += [(b["city"], b["trade"]) for b in brief]
        self.assertEqual(len(set(cycle)), len(discovery.TOWNS)*4)
        self.assertEqual(discovery.briefs(TODAY),discovery.briefs(TODAY))
        self.assertRaises(ValueError,discovery.briefs,TODAY,51)
        self.assertRaises(ValueError,self.batch,*([fixture()]*51))

    def test_no_external_or_review(self):
        with patch("socket.socket",side_effect=AssertionError("offline only")):
            result=self.batch(fixture(),fixture(review={"matched":True}))
        self.assertEqual(result["summary"],dict(added=1,held=1,pending=1,
            next="independent_verification",spent=0,sent=0))
        self.assertNotIn("review",result["queue"][0])
        self.assertEqual(result["queue"][0]["phone"],"+14075550142")
        self.assertEqual(sales.run(self.db,result["queue"],TODAY)["summary"]["drafts"],0)

    def test_no_directory_or_unrelated_domain(self):
        urls=["https://fictional.yelp.com/","http://fictional.example/",
              "https://unrelated.example/fictional","https://user@fictional.example",
              "https://fictional.example:8080/","https://fictional.example/?secret=x",
              "https://fictional.example.unrelated.com","https://127.0.0.1/"]
        self.assertFalse(self.batch(*(fixture(source=x) for x in urls))["queue"])

    def test_bad_inputs(self):
        rows=[None,[],fixture(after_hours="yes"),fixture(trade="healthcare"),
              fixture(checked="2027-01-01"),fixture(city="<html>"),fixture(state="GA"),
              fixture(phone="911"),fixture(evidence="just a website"),fixture(source=None),
              fixture(second_source="https://other.example"),fixture(secret="x")]
        self.assertEqual(len(self.batch(*rows)["holds"]),len(rows))

    def test_consolidation(self):
        other=fixture(name="Other Air",source="https://other.example",phone="4075550144")
        self.batch(fixture())
        result=self.batch(fixture(),fixture(source="https://fictional.example/"),
                          {**other,"phone":"+1 407 555 0142"},other)
        self.assertEqual(len(result["queue"]),2)
        self.assertEqual(result["summary"]["held"],3)
        self.assertEqual(result["queue"],self.batch(other)["queue"])
        self.assertEqual(len(discovery.pending(self.db,"2027-02-01")),0)

    def test_suppression_before_and_after_intake(self):
        row=self.batch(fixture())["queue"][0]
        self.db.execute("INSERT INTO suppressed VALUES (?)",(row["phone"],))
        self.assertFalse(discovery.pending(self.db,TODAY))
        self.assertEqual(self.batch(fixture())["holds"][0]["reason"],"suppressed")

    def test_previously_reviewed_contact(self):
        row=self.batch(fixture())["queue"][0]
        self.db.execute("INSERT INTO leads VALUES (?,?,?)",
                        ("prior",json.dumps({"lead":row}),"hold"))
        self.assertFalse(discovery.pending(self.db,TODAY))
        self.assertFalse(self.batch(fixture(name="Updated",phone="4075550143"))["queue"])


if __name__ == "__main__":
    unittest.main()
