"""Offline connector adapter. No network, mailbox writes, sending or scheduled polling.

Call ingest(team, provider, mailbox, message, approvals) once per full message.
Use a trusted connector's incoming-only Gmail read_email (format full) or Outlook
search_messages result with a full body. mailbox is the verified account address.
The host must check sender authenticity independently. approvals comes only from
the trusted operator's outbound ledger, never message text. Each approval binds
provider, mailbox, reviewed proposal ref, provider thread, outbound_id (RFC
Message-ID), and owner_reviewed=True. Matching replies grant no sending rights.

Quarantine results are returned to the operator, never persisted here. An
unambiguous known sender's refusal blocks contact even without thread approval.
Inspect quarantines before considering further outreach. No attachments, remote
HTML resources, snippets for positive classification, or arbitrary commands.
"""
import base64
from email.utils import getaddresses
from html.parser import HTMLParser
import json
import re

import crm
from engagement import classify
from sales import fingerprint


class _Text(HTMLParser):
    def __init__(self):
        super().__init__()
        self.chunks = []
        self.quotes = []

    def handle_starttag(self, tag, attrs):
        # End the exclusion at the matching closing tag. Otherwise a refusal
        # after quoted history can be hidden behind an earlier positive reply.
        if tag == "blockquote" or (self.quotes and tag == self.quotes[-1]) or any(
            k in ("class", "id") and ("gmail_quote" in (v or "") or "divRplyFwdMsg" in (v or ""))
            for k, v in attrs
        ):
            self.quotes.append(tag)
        if tag in ("div", "p", "br", "li"):
            self.chunks.append("\n")

    def handle_endtag(self, tag):
        if self.quotes and self.quotes[-1] == tag:
            self.quotes.pop()
            self.chunks.append("\n")

    def handle_data(self, data):
        if not self.quotes:
            self.chunks.append(data)


def _body(raw, html=False):
    if html:
        parser = _Text()
        parser.feed(raw)
        parser.close()
        if parser.quotes:
            raise ValueError("Ambiguous quoted thread")
        raw = "".join(parser.chunks)
    body = re.split(r"(?im)^\s*(?:on .+ wrote:|[-]+\s*original message|from:\s+.+@)", raw, 1)[0]
    # A refusal below inline quotes wins. A positive reply below a quote
    # cannot, by itself, qualify a prospect.
    visible = "\n".join(line for line in body.splitlines() if not line.lstrip().startswith(">"))
    if classify(visible) in ("opt_out", "negative"):
        return visible.strip()
    return re.split(r"(?m)^\s*>+", body, 1)[0].strip()


def _gmail_parts(p, depth=0):
    if depth > 10 or p.get("filename"):
        return
    mime = p.get("mime_type") or p.get("mimeType")
    if mime in ("text/html", "text/plain"):
        body = p.get("body") or {}
        raw = body.get("content")
        if not raw:
            data = body.get("base64_url_content") or body.get("data") or ""
            raw = base64.b64decode(data + "=" * (-len(data) % 4), altchars=b"-_", validate=True).decode()
        yield _body(raw, mime == "text/html")
    elif mime in ("multipart/mixed", "multipart/related", "multipart/alternative"):
        for child in p.get("parts") or ():
            yield from _gmail_parts(child, depth + 1)


def _address(value):
    if not isinstance(value, str):
        return None
    address = value.strip().lower()
    return address if re.fullmatch(r"[a-z0-9._+%-]+@[a-z0-9.-]+\.[a-z]{2,}", address) else None


def _extract(provider, m):
    if provider == "gmail":
        if {"SENT", "DRAFT"} & set(m.get("label_ids") or m.get("labelIds") or ()):
            raise ValueError()
        p = m["payload"]
        def headers(name):
            return [h["value"] for h in p["headers"] if h["name"].lower() == name]
        senders = [addr for _, addr in getaddresses(headers("from"))]
        subject = " ".join(headers("subject"))
        refs = " ".join(headers("in-reply-to")).split()
        thread = m.get("thread_id") or m.get("threadId")
        parts = list(_gmail_parts(p))
        preview = m.get("snippet")
    else:
        if m.get("isDraft"):
            raise ValueError()
        senders = [(m.get("from_recipient") or m.get("from") or m["sender"])["emailAddress"]["address"]]
        subject = m.get("subject") or ""
        refs = m.get("inReplyTo") or []
        if isinstance(refs, str):
            refs = refs.split()
        thread = m.get("conversationId")
        body = m.get("body") or {}
        kind = body.get("contentType", "").lower()
        parts = [_body(body["content"], kind == "html")] if kind in ("text", "html") else []
        preview = m.get("bodyPreview")
    if len(senders) != 1 or not _address(senders[0]):
        raise ValueError()
    return _address(senders[0]), subject, thread, refs, [v for v in parts if v], preview


def _hold(reason):
    return dict(state="quarantine", reason=reason, external_actions=[])


def ingest(team, provider, mailbox, message, approvals=()):
    """Return an internal Team.receive receipt or a non-actionable hold."""
    mailbox = _address(mailbox)
    if not mailbox or provider not in ("gmail", "outlook"):
        return _hold("account")
    try:
        sender, subject, thread, refs, parts, preview = _extract(provider, message)
    except (ValueError, KeyError, TypeError, AttributeError, RecursionError):
        return _hold("malformed")
    if sender == mailbox:
        return _hold("outbound")
    matches = []
    for lid, ref, state, raw in team.db.execute("SELECT lead_id,ref,state,content FROM proposals"):
        try:
            content = json.loads(raw)
            if _address(content["to"]) == sender and content["lead_id"] == lid and fingerprint(content) == ref:
                matches.append((lid, ref, state))
        except (ValueError, KeyError, TypeError, AttributeError, RecursionError):
            continue
    if not matches:
        return _hold("unknown sender")
    lids = {m[0] for m in matches}
    refusal = next((s for s in [subject, *(parts or [preview])]
                    if classify(s) in ("negative", "opt_out")), None)
    mid = message.get("id")
    if refusal:
        # Never require a valid event ID, copy approval or thread for a refusal.
        if len(lids) != 1 or not isinstance(mid, str) or not mid.strip():
            for lid in sorted(lids):
                crm.suppress(team.db, lid)
            return _hold("suppressed pending review")
        text = refusal
    else:
        if len(lids) != 1 or not isinstance(mid, str) or not mid.strip() or not parts:
            return _hold("identity or body")
        if not isinstance(thread, str) or not thread.strip() or not isinstance(refs, list) or len(refs) != 1:
            return _hold("thread")
        if not isinstance(refs[0], str) or not refs[0].strip():
            return _hold("reference")
        eligible = {ref for _, ref, state in matches if state not in ("rejected", "hold", "suppressed")}
        if not any(isinstance(a, dict) and a.get("provider") == provider and a.get("owner_reviewed") is True
                   and _address(a.get("mailbox")) == mailbox and a.get("thread") == thread
                   and a.get("outbound_id") == refs[0] and a.get("ref") in eligible for a in approvals):
            return _hold("unverified reply")
        if len({classify(s) for s in parts}) != 1:
            return _hold("conflicting parts")
        text = parts[0]
    key = "inbox_" + fingerprint([provider, mailbox, mid])
    try:
        return team.receive(next(iter(lids)), key, text)
    except (ValueError, TypeError, AttributeError, KeyError):
        return _hold("review ledger and suppression")
