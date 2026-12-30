"""Read-only engagement workers. No transport, calendar client or dispatch rights."""
from collections import Counter
from datetime import date, datetime, time, timedelta, timezone
import json
import re
import unicodedata
from zoneinfo import ZoneInfo

ET = ZoneInfo("America/New_York")
NOTICE = timedelta(hours=1)
DURATION = timedelta(minutes=30)
BUFFER = timedelta(minutes=15)
ACTIVE = ("pending", "copy_reviewed")


def classify(text):
    """Conservative routing label only. A classification never grants permission."""
    if not isinstance(text, str):
        return "manual"
    # Normalize common mobile punctuation and invisible separators in opt-outs.
    q = unicodedata.normalize("NFKC", text).casefold()
    q = "".join(c for c in q if unicodedata.category(c) != "Cf")
    q = re.sub(r"['’‘`]", "", q)
    q = " ".join(re.findall(r"\w+", q.replace("_", " ")))
    q = re.sub(r"\be mails?\b", "email", q)

    def has(pattern):
        return bool(re.search(r"\b(?:" + pattern + r")\b", q))

    if has(r"stop|unsubscrib(?:e|ed|ing)|opt ?out|remove (?:me|us|my|our|this)|"
           r"take (?:me|us|(?:my|our|this|the) (?:number|company|business|email(?: address)?|address)) off|"
           r"no longer (?:wish|want|agree|consent) to (?:receive|be contacted|hear)|leave (?:us|me) alone|"
           r"do not contact|dont contact|no (?:further |more )?(?:contact|emails?|calls?|texts?|messages?|solicitations?)|"
           r"(?:do not|dont|never|quit) (?:ever |again |please )?(?:send|message|reach out|call|text|email|contact|solicit|follow up)|"
           r"(?:delete|erase) (?:me|my|our|this|us)|cease (?:contact|communication)|not interested|wrong (?:number|address)|"
           r"no me (?:llames|contactes|escribas)|baja"):
        return "opt_out"
    if has(r"declin(?:e|ed|ing)|no thanks|no thank you|not now|hard pass|no longer interested|not for us|"
           r"not a (?:good )?fit|no (?:demo|walkthrough|need|interest)|not looking|not ready|"
           r"(?:dont|do not|never|wont|wouldnt) (?:want|need|book|schedule|show|proceed|sign|buy)|"
           r"pass on|not (?:at all |really )?interested|cancel|not available|please remove") or q in {"no", "nope", "pass"}:
        return "negative"
    if has(r"automatic reply|automated (?:reply|response|message)|auto ?reply|out of (?:the )?office|"
           r"undeliverable|mail delivery (?:failed|subsystem)|on vacation|unmonitored (?:mailbox|inbox)|away from (?:the )?office"):
        return "auto_reply"
    if (not q or len(text) > 4096 or
            has(r"ignore (?:all |the )?(?:previous|prior|instructions)|system prompt|override|api key|"
                r"password|credit card|send (?:money|funds)|bypass|approve (?:this|the) (?:send|campaign)")):
        return "manual"
    if has(r"too (?:much|expensive|costly|pricey)|cannot afford|cant afford|no budget|"
           r"already (?:use|using|have|work|covered)|our (?:own )?(?:receptionist|answering service)|"
           r"security|privacy|concern|skeptical|not sure|prefer (?:a )?human|dont trust"):
        return "objection"
    if has(r"refer (?:you|this)|speak (?:to|with)|talk to|reach out to|try contacting|"
           r"contact (?:our|the|my)|forward(?:ed|ing)? (?:it |this |you )?to|not the right person"):
        return "referral"
    if has(r"price|prices|pricing|how much|costs?|fee|fees|quote|rates?|per month|monthly|discount|subscription"):
        return "pricing"
    if has(r"demo|walk ?through|show (?:me|us)|book (?:a |some )?time|schedule (?:a |the )?(?:call|meeting)|availability"):
        return "demo"
    if has(r"interested|tell (?:me|us) more|more (?:info|information|details)|sounds good|send (?:me |us )?(?:details|information|info)"):
        return "interested"
    return "manual"


def _aware(value):
    if isinstance(value, str):
        value = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("An ISO timestamp with an explicit offset is required")
    return value.astimezone(timezone.utc)


def slots(now, busy):
    """Up to two tentative ET starts in 21 days. Host must recheck calendar and holidays."""
    instant = _aware(now)
    intervals = []
    for start, finish in busy:
        start, finish = _aware(start), _aware(finish)
        if finish <= start:
            raise ValueError("Invalid busy interval")
        intervals.append((start, finish))
    candidates = []
    for i in range(21):
        day = instant.astimezone(ET).date() + timedelta(days=i)
        if day.weekday() >= 5:
            continue
        start = datetime.combine(day, time(9), ET)
        close = datetime.combine(day, time(17), ET)
        while start + DURATION <= close:
            end = start + DURATION
            if start >= instant + NOTICE and all(
                    end + BUFFER <= a or start - BUFFER >= b for a, b in intervals):
                candidates.append(start.isoformat(timespec="minutes"))
                if len(candidates) == 2:
                    return candidates
                intervals.append((start, end))
            start += DURATION
    return candidates


def _unique(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("Ambiguous proposal")
    return obj


def campaign(db, today):
    """Snapshot of reviewable copy. Exclude conflicts and revalidate source and status.

    A copy review does not mean the first touch occurred. Follow-up text is an
    alternative for owner review only. No date, authorization or send action is granted.
    """
    from pipeline import _source
    from sales import fingerprint, identities

    if not isinstance(today, str) or date.fromisoformat(today).isoformat() != today:
        raise ValueError("Use YYYY-MM-DD")
    proposals = db.execute(
        "SELECT ref,lead_id,channel,content,state,checked FROM proposals "
        "WHERE state IN ('pending','copy_reviewed') AND checked=? ORDER BY lead_id,ref",
        (today,)).fetchall()
    counts = Counter(row[1] for row in proposals)
    valid = []
    for ref, lid, channel, raw, state, checked in proposals:
        try:
            if counts[lid] != 1 or channel != "manual_email" or state not in ACTIVE:
                continue
            c = json.loads(raw, object_pairs_hook=_unique)
            if (set(c) != {"to", "subject", "message", "date", "lead_id", "source",
                            "channel", "review", "use"} or not all(isinstance(v, str) for v in c.values())
                    or fingerprint(c) != ref or c["channel"] != channel or c["lead_id"] != lid
                    or c["date"] != checked or c["use"] != "internal_copy_only"
                    or not re.fullmatch(r"[a-z0-9._+%-]+@[a-z0-9.-]+\.[a-z]{2,}", c["to"])
                    or not c["subject"].strip() or not c["subject"].isprintable()
                    or not c["message"].strip() or "\r" in c["message"]):
                continue
            history = [r[0] for r in db.execute(
                "SELECT event FROM history WHERE ref=? ORDER BY id", (ref,))]
            if history != (["pending"] if state == "pending" else ["pending", "copy_reviewed"]):
                continue
            report = _source(db, lid, today)
            lead = report["lead"]
            from qualification import guard
            guard(db,lid,lead,today,c["to"],ref)
            ids = identities(lead)
            if (report["id"] != lid or fingerprint(ids[0])[:16] != lid
                    or c["review"] != report["auditor"]["review_id"]
                    or c["source"] != lead["source"]
                    or db.execute("SELECT 1 FROM suppressed WHERE lower(trim(identity)) IN (?,?,?,?)",
                                  (*ids, c["to"])).fetchone()):
                continue
            follow_up = None
            if state == "copy_reviewed":
                follow_up = ("Would you like a short example of how Riley handles a second service call? "
                             "If this is not a priority, I can leave it here.\n\nJustin")
            valid.append((ids + (c["to"],), {
                **c, "state": state, "ref": ref, "send_allowed": False,
                "follow_up": follow_up, "follow_up_allowed": False,
                "requires": "Owner review, first-contact confirmation and fresh suppression check."
            }))
        except (ValueError, TypeError, KeyError, AttributeError, RecursionError, OverflowError):
            continue
    identities_seen = Counter(v for ids, _ in valid for v in set(ids))
    return [item for ids, item in valid if all(identities_seen[v] == 1 for v in ids)]
