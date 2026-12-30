"""Private review only. Combine a Google free/busy result and two Outlook views.

The trusted caller queries all three for the SAME interval, with Graph's
availability_view_interval=15. Stamp captured_at just before the first read.
Discard provider responses after projection. No event details are needed.
"""
from datetime import timedelta
import re

from engagement import _aware, BUFFER, DURATION, ET, slots

STEP = timedelta(minutes=15)
TTL = timedelta(minutes=15)
FIELDS = {"captured_at", "start", "end", "google", "outlook_primary", "outlook_support"}


def _one(response, field):
    rows = response.get(field) if isinstance(response, dict) else None
    if type(rows) is not list or len(rows) != 1 or type(rows[0]) is not dict:
        raise ValueError("Missing or ambiguous calendar")
    row = rows[0]
    if row.get("error") is not None or row.get("errors") not in (None, []):
        raise ValueError("Provider returned an error")
    return row


def collect(start, end, captured_at, google, primary, support, *, outlook_ids):
    """Use structuredContent from primary Google calendar and separate Graph reads."""
    g = _one(google, "calendars")
    if g.get("calendar_id") != "primary":
        raise ValueError("Wrong Google calendar")
    if (not isinstance(outlook_ids, (tuple, list)) or len(outlook_ids) != 2
            or not all(isinstance(s, str) and s.strip() for s in outlook_ids)
            or outlook_ids[0].casefold() == outlook_ids[1].casefold()):
        raise ValueError("Expected distinct Outlook accounts")
    data = dict(start=start, end=end, captured_at=captured_at, google=g.get("busy"))
    for key, payload, identifier in zip(("outlook_primary", "outlook_support"),
                                       (primary, support), outlook_ids, strict=True):
        row = _one(payload, "value")
        if row.get("schedule_id") != identifier:
            raise ValueError("Wrong Outlook schedule")
        data[key] = row.get("availability_view")
    intervals(data, captured_at)
    return data


def intervals(snapshot, now):
    """Validate coverage and block all time outside it, including meeting buffers."""
    if type(snapshot) is not dict or set(snapshot) != FIELDS:
        raise ValueError("Expected three complete sanitized calendar readings")
    current = _aware(now)
    start, end, stamp = (_aware(snapshot[k]) for k in ("start", "end", "captured_at"))
    if not stamp <= current < stamp + TTL:
        raise ValueError("Refresh all calendar readings")
    if not timedelta(0) < end - start <= timedelta(days=31) or (end - start) % STEP:
        raise ValueError("Invalid coverage window")
    if end <= current:
        raise ValueError("Expired coverage window")
    # All generated starts are within the scheduler's 21-day horizon.
    blocked = [(min(current, start) - STEP, start), (end, max(end, current + timedelta(days=23)))]
    if blocked[-1][0] == blocked[-1][1]:
        blocked.pop()
    entries = snapshot["google"]
    if type(entries) is not list:
        raise ValueError("Missing Google busy list")
    for item in entries:
        if type(item) is not dict or set(item) != {"start", "end"}:
            raise ValueError("Invalid Google busy entry")
        a, b = _aware(item["start"]), _aware(item["end"])
        if b <= a or a >= end or b <= start:
            raise ValueError("Invalid Google interval")
        blocked.append((a, b))
    for key in ("outlook_primary", "outlook_support"):
        view = snapshot[key]
        if (type(view) is not str or len(view) != (end - start) // STEP
                or not re.fullmatch("[0-4]+", view)):
            raise ValueError("Missing or incomplete Outlook coverage")
        # Tentative, busy, away and working elsewhere are all holds.
        for match in re.finditer("[1-4]+", view):
            blocked.append((start + STEP * match.start(), start + STEP * match.end()))
    return [(a.isoformat(), b.isoformat()) for a, b in blocked]


def suggest(snapshot, now):
    """Up to two tentative Eastern times. A fresh recheck is required before use."""
    times = slots(now, intervals(snapshot, now))
    if any(_aware(t) - BUFFER < _aware(snapshot["start"]) or
           _aware(t) + DURATION + BUFFER > _aware(snapshot["end"]) for t in times):
        raise ValueError("Slot outside coverage")
    return dict(tentative=times, timezone=ET.key, duration_minutes=30, booked=False,
                external_actions=[], requires="Check holidays, availability and approvals again.")
