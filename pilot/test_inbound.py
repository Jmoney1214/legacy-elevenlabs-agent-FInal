import base64
import json
import unittest
from inbound import ingest
from pipeline import prepare, decide
import sales
from team import Team
from test_sales import DAY, example


class InboxTest(unittest.TestCase):
    def setUp(self):
        self.db = sales.open_store(":memory:")
        self.addCleanup(self.db.close)
        self.team = Team(self.db)
        self.lid = sales.run(self.db, [example()], DAY)["reports"][0]["id"]
        self.sender = "office@air.example"
        self.mailbox = "sales@demo.example"
        self.ref = prepare(self.db, self.lid, dict(email=self.sender, source=example()["source"],
            verified_on=DAY, subject="Calls", hook="You offer AC repair.", question="Who answers?"), DAY)["ref"]
        decide(self.db, self.ref, "copy_reviewed", DAY)
        self.ok = dict(provider="gmail", mailbox=self.mailbox, thread="abc", outbound_id="<out@example.test>",
                       ref=self.ref, owner_reviewed=True)
        self.body = "Can we schedule a demo next Tuesday?"
        self.g = dict(id="in-01", thread_id="abc", payload=dict(mime_type="text/plain", headers=[
            dict(name="From", value="Office <OFFICE@air.example>"), dict(name="In-Reply-To", value=self.ok["outbound_id"])],
            body=dict(content=self.body)))
        self.o = dict(id="in-02", conversationId="abc", inReplyTo=[self.ok["outbound_id"]],
                      from_recipient=dict(emailAddress=dict(address=self.sender)),
                      body=dict(contentType="html",content="<p>What is the price?</p><blockquote>STOP</blockquote>"))

    def gmail(self, **kwargs):
        return ingest(self.team,"gmail",self.mailbox,self.g,[{**self.ok,**kwargs}])

    def test_verified_and_replayed(self):
        self.assertEqual(self.gmail()["label"],"demo")
        self.assertTrue(self.gmail()["replay"])
        journal = self.db.execute("SELECT * FROM journal").fetchall()
        self.assertEqual(len(journal),1)
        self.assertNotIn(self.body, str(journal))

    def test_outlook(self):
        result = ingest(self.team,"outlook",self.mailbox,self.o,[dict(self.ok,provider="outlook")])
        self.assertEqual(result["label"],"pricing")
        self.assertEqual(result["external_actions"],[])

    def test_outlook_refusal_after_nested_quotes(self):
        self.o["body"]["content"] = ("<p>Show me a demo</p><blockquote><blockquote>Old text</blockquote>"
                                     "Quoted reply</blockquote><p>Unsubscribe</p>")
        r = ingest(self.team,"outlook",self.mailbox,self.o,[dict(self.ok,provider="outlook")])
        self.assertEqual(r["state"], "suppressed")

    def test_new_refusal_below_plain_text_quote(self):
        self.g["payload"]["body"]["content"] = "Demo?\n> Original\n>> Older\nUnsubscribe"
        self.assertEqual(self.gmail()["state"], "suppressed")

    def test_quoted_refusal_does_not_override_new_reply(self):
        self.g["payload"]["body"]["content"] = "Show me a demo\n> Unsubscribe"
        self.assertEqual(self.gmail()["label"], "demo")

    def test_gmail_refusal_after_div_and_malformed_quote(self):
        payload = self.g["payload"]
        payload["mime_type"] = "text/html"
        payload["body"]["content"] = 'Demo?<div class="gmail_quote"><div>prior</div>'
        self.assertEqual(self.gmail()["state"], "quarantine")
        payload["body"]["content"] += "</div>Take our company off your list"
        self.assertEqual(self.gmail()["state"], "suppressed")

    def test_reject_unverified(self):
        before=self.db.total_changes
        for key in self.ok:
            self.assertEqual(self.gmail(**{key:"other"})["state"],"quarantine")
        self.assertEqual(ingest(self.team,"gmail",self.mailbox,self.g)["state"],"quarantine")
        self.assertEqual(self.db.total_changes,before)

    def test_unrelated(self):
        before=self.db.total_changes
        self.g["payload"]["headers"][0]["value"]="another@air.example"
        self.g["payload"]["body"]["content"]="stop"
        self.assertEqual(self.gmail()["state"],"quarantine")
        self.assertEqual(self.db.total_changes,before)

    def test_opt_out_before_thread(self):
        self.g["payload"]["headers"].pop()
        self.g["payload"]["body"]["content"]="Unsubscribe"
        self.assertEqual(ingest(self.team,"gmail",self.mailbox,self.g)["state"],"suppressed")
        self.assertEqual(self.db.execute("SELECT count(*) FROM suppressed").fetchone()[0],4)

    def test_missing_id(self):
        self.o.pop("id")
        self.o["subject"]="Stop contacting us"
        ingest(self.team,"outlook",self.mailbox,self.o)
        self.assertEqual(self.db.execute("SELECT status FROM leads").fetchone()[0],"suppressed")

    def test_mime_parts(self):
        data=base64.urlsafe_b64encode(b"Too expensive.\nOn Tuesday, Justin wrote:\nDemo?").decode()
        self.g["payload"].update(mime_type="multipart/mixed",parts=[
            dict(mime_type="text/plain",body=dict(base64_url_content=data)),
            dict(mime_type="text/plain",filename="file.txt",body=dict(content="unsubscribing"))])
        self.assertEqual(self.gmail()["label"],"objection")

    def test_preview(self):
        self.o.pop("body")
        self.o.update(bodyPreview="I want a demo")
        self.assertEqual(ingest(self.team,"outlook",self.mailbox,self.o,[dict(self.ok,provider="outlook")])["state"],"quarantine")
        self.o.update(bodyPreview="No thanks")
        self.assertEqual(ingest(self.team,"outlook",self.mailbox,self.o)["state"],"suppressed")

    def test_drafts_and_sent(self):
        for flag in ["SENT","DRAFT"]:
            self.g.update(label_ids=[flag])
            self.assertEqual(self.gmail()["state"],"quarantine")
