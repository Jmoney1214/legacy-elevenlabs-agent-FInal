import json
import unittest

from availability import collect, suggest

NOW = "2026-12-29T19:43:29-05:00"
START = "2026-12-30T08:45:00-05:00"
END = "2026-12-30T12:45:00-05:00"
IDS = ["one@example.test", "two@example.test"]


def payloads():
    return [{"calendars": [{"calendar_id": "primary", "busy": [], "errors": []}]}] + [
        {"value": [{"schedule_id": person, "availability_view": "0" * 16,
                    "schedule_items": [{"subject": "sensitive"}]}]} for person in IDS]


def snapshot(*args):
    return collect(START, END, NOW, *(args or payloads()), outlook_ids=IDS)


class AvailabilityTests(unittest.TestCase):
    def test_empty_coverage_is_bounded(self):
        data = snapshot()
        self.assertNotIn("@", json.dumps(data))
        self.assertNotIn("sensitive", json.dumps(data))
        result = suggest(data, NOW)
        self.assertEqual(result["tentative"], ["2026-12-30T09:00-05:00", "2026-12-30T10:00-05:00"])
        self.assertIs(result["booked"], False)
        self.assertEqual(result["external_actions"], [])

    def test_all_calendars_and_buffers(self):
        g, p, s = payloads()
        g["calendars"][0]["busy"] = [{"start": "2026-12-30T14:00:00Z", "end": "2026-12-30T14:18:00Z"}]
        p["value"][0]["availability_view"] = "0000100000000000"
        s["value"][0]["availability_view"] = "0000000432000000"
        self.assertEqual(suggest(snapshot(g,p,s), NOW)["tentative"], ["2026-12-30T11:30-05:00"])

    def test_no_fallback_outside_coverage(self):
        self.assertEqual(suggest(dict(snapshot(),outlook_primary="1"*16),NOW)["tentative"], [])
        self.assertEqual(suggest(dict(snapshot(),outlook_support="2"*16),NOW)["tentative"], [])

    def test_unavailable_or_wrong_accounts(self):
        g,p,s = payloads()
        self.assertRaises(ValueError,snapshot,g,s,p)
        self.assertRaises(ValueError,snapshot,g,p,p)
        self.assertRaises(ValueError,snapshot,None,p,s)
        self.assertRaises(ValueError,snapshot,g,{},s)
        g["calendars"][0]["errors"] = [{"reason":"denied"}]
        self.assertRaises(ValueError,snapshot,g,p,s)
        g,p,s = payloads()
        s["value"][0]["error"] = {}
        self.assertRaises(ValueError,snapshot,g,p,s)

    def test_coverage_and_freshness(self):
        for edit in [dict(outlook_support="0"*15),dict(outlook_primary="0"*15+"?"),
                     dict(google=None),dict(google=[dict(start=END,end=START)]),
                     dict(end="2026-12-30T11:47:00-05:00"),dict(start="2026-12-30T08:45:00")]:
            self.assertRaises(ValueError,suggest,dict(snapshot(), **edit),NOW)
        for instant in ["2026-12-29T19:43:28-05:00", "2026-12-29T19:58:29-05:00", "2026-12-30T00:00:00"]:
            self.assertRaises(ValueError,suggest,snapshot(),instant)
