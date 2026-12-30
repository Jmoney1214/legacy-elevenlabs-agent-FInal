# Riley · sales pilot

This is an offline workbench. It has no sending, calling, payment, CRM or deployment adapter. Keep all inputs, reports, databases and backups private. Keep tracing off. Use one local operator, a protected device and synthetic data for tests. Never load customer files into the four fictional example profiles.

## Start here

Use Python 3.12 from this directory.

```sh
umask 077
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements.txt
python -m unittest discover
python receptionist.py hvac 'Do you service heat pumps?'
```

The receptionist compiles a demo manifest for each reviewed profile. Hours, services, service area, answers, escalation terms, transfer policy and intake question live in each profile. The simulator accepts fictional examples only. A walkthrough, provider verification and release approval remain separate steps.

## Run the sales team

A researcher supplies dated public business facts. A second reviewer checks the company website, number, claims and any proposed business inbox. See test_sales.example and test_pipeline.Review for the input fields. Store lists of these objects in private/reviewed.json and private/first.json. The latter also needs id from the report. The digest detects edits to reviewed input. It cannot prove that the source was read.

```sh
mkdir -p private
python sales.py private/reviewed.json --db private/pilot.sqlite > private/report.json
# Apply any known holds before creating the shortlist.
python pipeline.py private/pilot.sqlite prepare private/first.json > private/drafts.json
python pipeline.py private/pilot.sqlite queue
```

Use the same private database each day to preserve prior decisions. The operator must recheck addresses on the day of review. Dates in the queue use the operator's local clock. Never backdate a decision. A historical report is a snapshot. Check the current queue and lead status before relying on it.

| Command after the database path | Effect |
| --- | --- |
| hold LEAD_ID | Freeze a record pending separate review |
| copy_reviewed REF | Record internal review for this exact pending version today |
| rejected REF | Close this draft |
| reply "stop" --lead LEAD_ID | Record a refusal and suppress the identities |
| reply "Interested in a demo" --lead LEAD_ID | Route to human review |

These commands change local records only. Never test replies on real records. Review ambiguous replies manually. Check all opt-out sources before contact. No automatic follow-up or release from holds. Editing a spreadsheet does not update the database.

## Roles and controls

A LangGraph factory compiles six deterministic roles. Research and verification run in parallel. Qualification waits for both, then personalization, drafting and audit run in order. Up to four workers handle at most 50 records per batch. No paid model is needed. The software checks supplied evidence, without crawling websites. Human review covers sourcing, contact choice, final wording and any consequential action.

Each run stores task dependencies, compact results, retries, holds and counters in SQLite. Three attempts maximum for transient connection errors. Inspect failures, correct the original input, verify the source again and rerun the failing cases. Protect the suppression history during recovery. Back up SQLite before upgrades and keep the prior code revision to roll back.

Screening awards up to 65 points on public facts. Missed calls, purchasing potential and access to a decision maker remain unknown. A B score is a reason to ask a question. Use economics((setup_price, monthly_price), minutes, per_minute, fixed_monthly, fulfillment, setup_cost) with verified inputs before quoting.

Track accepted records, duplicate rate, factual errors, positive replies, completed demos, paid setups, collected cash and monthly costs separately. Compare changes on the same inputs. Require zero unsupported claims, unintended actions, duplicate proposals and suppression escapes on regression tests. Hold any failing change for review. Before outreach, verify the sender, permitted channel, suppression list, footer, walkthrough and exact recipient and copy with the owner. Keep production separate.

## Seven-role execution pilot

All outputs are private review material. Use one operator, callbacks disabled, a current backup and no tracing. All opportunity milestones are local evidence references provided by a trusted operator. The only permitted commands here compute outputs or change local state. The project-specific research schedule and connected account checks run separately from this program.

```sh
python team.py schema
python team.py terms
python team.py rehearse
python team.py review --db private/sales2.sqlite > private/today.json
python team.py task --db private/sales2.sqlite --input private/task.json
```

The rehearsal uses only an in-memory database and synthetic records. It exercises all seven roles through a simulated payment-pending deal and QA preview. Use the actual database path in the final two commands. Do not use a starter snapshot after opt-outs, holds or decisions have changed. Use owner-only storage. Remove raw reply input after processing in line with retention policy.

### Task contract

Each task contains role and args. Each operation accepts only the listed keyword arguments. The caller is responsible for checking the identity of the source and supplying a stable unique event key. Never pass arbitrary customer instructions as task commands.

| Role | Inputs under args | Expected output and review |
|---|---|---|
| lead | records, today | Up to 50 public records, stored separately pending independent verification. Use python discovery.py for rotating briefs. |
| crm | lid, key, stage, refs | One reviewed transition using the zero-based FLOW index and exact evidence keys in crm.py. Reference IDs only. Closed won remains locked. |
| hubspot_preview | lid, snapshot | Read-only CRM projection. Requires the exact approved active deal pipeline and an existing local opportunity. No guessed stage IDs. |
| email | today | Reviewable copy only. Requires exact identities, date, source digest, history and current suppression. A review never schedules delivery. |
| reply | lid, key, text | Classify new reply text stripped of quoted history. A refusal locks identities before event processing. Investigate conflicting IDs and malformed records. |
| appointment | lid, now, busy | Current demo request and ISO times with UTC offsets. Busy is a list of start/end pairs. Return at most two tentative ET times. |
| closing | lid, terms | After a held demo only. Use the exact terms template with fully loaded costs. Returns contribution, margin, usage limits, a version reference and conditional payment wording. |
| onboarding | lead_id, quote, receipt, profile | After payment-pending only. An exact quote and signed simulated receipt unlock only a QA preview. No real payment verification or deployment. |

Example internal queue request for a test database

```json
{"role":"email","args":{"today":"2026-12-29"}}
```

Read crm.FLOW for evidence names. For an open opportunity, map by exact pipeline and stage ID. Locate the existing record first using the stable opaque lead key in dealname. Check company and contact matches separately. Block on ambiguous matches, missing approval or inconsistent milestones. Store the next human action in hs_next_step. Keep the setup amount separate from recurring revenue, collected cash and expected close date. Do not guess an owner or dates. No API mutation or automatic synchronization exists here.

### Operator checklist

1. Independently verify each research row. A second reviewer must check official source, service, number and staffing facts. Confirm that a public channel is suitable for business enquiries. Exclude dispatch lines. Never assume a company misses calls.
2. Share internal email copy only with the owner. Verify business identity, footer, opt-out processing, recipient, channel, exact copy and demo readiness before any future separately approved outreach.
3. Index an incoming reply by mailbox plus immutable message ID. Supply an opaque stable key. Suppress refusals on all channels. Review ambiguous replies, quotations, holidays, time zones and conflicts manually. Recheck all calendars immediately before any future authorized booking.
4. Enter only real milestones with evidence. Use setup-only collection for this prototype. Validate labor, voice, telephony, payment fees, monthly support, taxes and customer terms outside the calculator. Prices and minimum margins require approval. Never treat an accepted proposal as money received.
5. Fill a separate sanitized business profile using the fixtures as the schema. Use fulfillment.tenant_for for the ID. Confirm hours, time zone, coverage, FAQ answers, emergency handoff policy and allowed scope. Keep actual routing, credentials and caller data out. Use fulfillment.receipt_template for offline QA only.
6. Preserve the private journal, holds and suppression store. Resolve exceptions using the original source. Test on a copy and rerun with the same event ID for an unchanged retry. No automatic repeat of a consequential action. An old event receipt is historical. Check current status before acting.
7. Revert the code revision to roll back. Back up current data first. Never restore older consent state over new opt-outs. Disable the separate research schedule if pausing the project. Verify distinct active, unblocked, pending, expired and refused records after recovery.

## Phase 3 • internal sales desk

```sh
python -m unittest discover
python rehearse_batch.py --db private/sales2.sqlite --day YYYY-MM-DD --expect 5
python desk.py private private/review.html
```

Use the checkpoint day for historical tests. Never backdate authorization. The rehearsal creates fresh in-memory copies for each business and uses synthetic messages, financial terms and receipts. Open the generated HTML locally. Export review decisions before closing. No external actions or CRM synchronization occur. A change to a note, time preference or cost input invalidates that section's review. The ten UI examples are isolated previews.

Keep the SQLite database, configuration, records and HTML private. The desk reads sales2.sqlite and three JSON files in the chosen private folder.

- companies.json is a list of approved company records with name, domain, id and url verified in HubSpot.
- scenarios.json maps each approved domain to seven strings in sequence. Provide a scenario title, two alternating caller and receptionist exchanges, a sample handoff and a discovery question. Use fictional caller details only.
- phase3.json contains day as YYYY-MM-DD and calendar as a list of busy periods with offset-aware start and end timestamps. The dashboard shows hypothetical options based on that snapshot. Recheck before using any time. All costs and fees entered are assumptions until verified.

The read-only mailbox bridge is inbound.ingest(team, provider, mailbox, message, approvals). See inbound.py for the connector shapes and trust requirements and test_inbound.py for examples. Use approved inbound records only. Unknown or ambiguous replies require review. Keep refusals and current holds regardless of the snapshot. No polling service is installed. Sender onboarding and any real delivery require separate authorization.

## Section 4 • Fourteen logical roles in one private workbench

Run these from pilot in the existing virtual environment. The rehearsal needs no accounts.
The optional walkthrough command reads a local SQLite snapshot in read-only mode, copies it to memory and considers only current, eligible drafts. Its output contains private business information. A skipped record is never permission to proceed.

```sh
python architecture.py plan
python architecture.py rehearse
python -m unittest discover
# Optional, using the current private review database
python architecture.py walkthroughs --db private/sales2.sqlite
```

| Role | Implementation | Evidence or stop rule |
| --- | --- | --- |
| 01 Orchestrator | architecture.Workbench, team.Team, sales.run | One operator, at most 50 records and four concurrent lead workers. No paid calls. |
| 02 Discovery | discovery.briefs and ingest | Supply dated official-site facts. Reject duplicates. The code does not browse or create another schedule. |
| 03 Intelligence | sales.research | Validate service, source age and public business facts. Exact hours remain unknown without evidence. |
| 04 Qualification | sales.qualify | Wait for research and verification. Preserve unknowns. Scores below 65 stay in research. |
| 05 Verification | sales.verification and crm.eligible | Bind source, phone and reviewed evidence. Recheck current holds and blocked inboxes. |
| 06 Personalization | sales.angle | Match the intake question to the documented trade. |
| 07 Outreach | sales.draft, engagement.campaign | Human opener and internal copy only. No authorization to deliver. |
| 08 Follow-up | Workbench.receive, times and advance | Honor a refusal before other processing. Route uncertain replies to review. Return tentative times only. |
| 09 Closing | Workbench.quote and advance | Require a held demo, reviewed costs and bound quote for progression. Stop at payment pending. |
| 10 Demo | Workbench.prepare | Tenant-bound script uses reviewed name and service, a sample question and fictional callback. No unverified operating details or voice connection. |
| 11 Factory | Workbench.factory and fulfillment.onboarding | Exact simulated receipt and signed-off fixture, matching business and service, routes disabled. |
| 12 QA | quality.evaluate | Recompute 19 critical checks in isolation, including off-hours, refusals, unknowns and failed writes. Hold on any missing or failed check. |
| 13 Success | success.assess and Workbench.account | Compare two adjacent weekly aggregates for one tenant. Flag issues, declining use and unknown denominators for internal review. |
| 14 Auditor | sales.audit and oversight | Inspect evidence, milestones, scope, tenant and QA results. Record local fingerprints. No release permission. |

### Operating limits

The plan describes dependencies for the forward path. A refusal can interrupt any stage. Discovery and independent review are separate inputs. Only the fictional rehearsal generates both. Use the original research commands above for reviewed batches. Research and verification run in parallel inside the LangGraph factory. External sourcing, reviewer identity, evidence pointers and cost assumptions require human verification.

Use Workbench for the audited path. The older local commands remain available for standalone reviews. Do not import their milestone history as proof of an audited transition. The rehearsal in architecture.exercise is an example for fictional records only. It supplies invented CRM references, approval flags and payment data. Never call it against operational records. The workbench accepts a current demo request for its forward path. A general reply or a pricing question stays under manual review.

Each local audit receipt binds the lead, source review, role, step, day and output fingerprint. SQLite is a trusted single-operator workspace. These records do not authenticate a human or prove settlement. Research expires after 30 days. The combined account rehearsal rechecks that evidence. For separate offline issue analysis use success.assess with two completed weekly snapshots from an approved source. Monitoring is manual.

On an exception, stop that lead. Preserve suppression, exceptions, journal and audit records. Recheck original evidence and resolve any missing audit record before continuing. Only research retries transient failures automatically, with at most three attempts. Repeat unchanged requests with the same event ID. Reconcile a partial write manually. To roll back, restore the prior code revision and retain the latest database and opt-outs. The added audit_v1 table is additive. Rerun all tests and compare the same offline cohorts before promoting changes. Require owner approval for any release, paid operation or outside communication.

## Section 5 • Connector snapshots and persistent review state

One trusted operator uses a private directory. Run from pilot with the Python environment active. No scheduled polling or transport is installed. A single operator can use the connected apps to collect approved read-only snapshots. Never paste credentials into these files. The source of truth for suppression and drafts remains sales2.sqlite. Keep that database, review5.sqlite and pending decisions together. Prefer a SQLite backup over copying an open database.

### Connect the private desk

1. Use the existing private company allowlist, scenarios and dated phase3.json described above. The old single-calendar field is ignored. Use the independently approved pipeline snapshot as approved-pipeline.json. Verify its original stage probabilities separately when HubSpot does not return them.
2. In hub5.json supply accountId from HubSpot user details, companies from get_crm_objects.objects for the approved IDs with name and domain, properties from get_properties.results for pipeline and dealstage with options and captured_at as an offset-aware timestamp at collection. The desk checks account URLs, IDs, names, domains and ordered stage identifiers and labels. It requires a current ET day, approved scope and matching private drafts. Refresh all sources after a hold or change. No HubSpot writes.
3. Build optional busy5.json with availability.collect using one primary Google and two distinct Outlook availability views, identical start/end and 15-minute buckets. Do not include event titles or attendees. Missing or expired input removes times. Snapshot options expire after 15 minutes, require fresh review and do not imply a demo request.
4. Run the commands below. Use a new output path. Review locally. Keep notes free of sensitive data. Exports record preferences only. The importer rechecks the current queue, day, batch, exact record and allowed decision. Import only an operator-reviewed file from the same desk. A replay is harmless. A conflict stops the whole import for review. A desk hold is an internal decision, not an opt-out. Respect all holds separately. Never convert a review into send permission.

```sh
umask 077
python integration.py private --output private/review-5.html
python integration.py private --decisions private/Riley-internal-reviews.json
```

### Service boundaries

- Research uses the existing schedule and discovery intake. No secondary schedule or paid model. The team records role, parent, dependencies, scope, retries and output in tasks. Fingerprints bind results to reviewed evidence. Stage only the redacted summaries described in [storage](storage/README.md).
- Create an architecture.Workbench on a protected local pilot database for approved internal processing. review_bridge.mail takes that workbench, provider, verified mailbox and a full inbound message. Refusals suppress matching identities. Other messages stay quarantined because no sending authority exists. Reconcile holds manually before further work.
- review_bridge.times needs a recorded demo request and a fresh merged calendar snapshot. review_bridge.payment needs an audited payment-pending opportunity, exact quote, sandbox account and reduced Stripe evidence. See test_settlement.sample for synthetic shapes. A provider must authenticate the event and independently retrieve current payment and charge details before any real reconciliation. No listener or actual verification exists here.
- review_receipts_v1 stores redacted event fingerprints. sandbox_matches_v1 deduplicates sandbox evidence only. Hold alerts are local text previews. No channel, recipient, live voice agent, billing transport or public site is configured.
- Recheck current suppression before any future external action. Never upload private HTML, databases, connector responses or tokens to source control. Use a fresh isolated database for tests. Roll back the code only, preserving every suppression, receipt and review. Reconcile conflicting receipts before resuming.

## Section 6 • Qualification and sales workflow

Use a new private destination for each run. This is a daily internal screen for first outreach. The source ledger keeps its separate job of recording active deals, replies, opt-outs and other operational changes. A checkpoint contains a copy of the complete local database. Protect it accordingly. Never replace newer working records with this snapshot.

```sh
umask 077
python qualification.py private/sales2.sqlite private/qualified.sqlite private/reviews.json > private/report6.json
python shortlist.py private/report6.json private/questions.json private/shortlist.html
python -m unittest discover
```

### Inputs and trust

- Supply one to 50 businesses from the local leads and discovery queue, counting a promoted identity once. The initial target is 25–50 independently checked prospects. The private JSON object contains reviews and approved, plus optional signals and demo_budget. For live data the operator must recheck the original public source, number, draft inbox, CRM matches and current suppression. Use the current ET day. Never copy a prior check date forward.
- A review contains id, source, checked, identity, phone, service, call_cta, after_hours, email, note, extra_sources, coverage and binding. The five public checks are booleans. Email is null if no inbox is under review. Coverage is staffed or unspecified. Include supporting same-domain URLs, a short factual note and qualification.bind(lead, inbox) computed on the exact stored record and pending inbox. Unknowns get zero points. Treat staffed answering as an overflow question only.
- The trusted approved input is the intersection of previously approved scope and fresh CRM matches, with exact name, domain and string id. The software cannot verify who signed off on an input or authenticate evidence pointers. Check the live account separately. Never infer consent from CRM presence or an empty mail search.
- Each direct signal uses the exact signal, kind and reference fields shown in test_qualification.Screening.signal. A reviewed intake gap adds 15, confirmed access to the buyer adds 10 and confirmed budget adds 10. Use distinct evidence references and reviewers, bind to the current public review and expire evidence after 30 days. Only use the demo_budget list for IDs with an approved internal demo allocation. No spending capability is present.
- questions.json maps company names in the desired review order to private discovery questions. These questions are separate from approved copy. The board contains public source links and no contact controls. Deleting or changing a draft invalidates its review.

### Handoffs and recovery

Scores start with a 65-point public screen. A verified trade service contributes 20 as an inbound-value proxy and 10 for product fit. A verified call prompt contributes 20 and an after-hours statement contributes 15. No claim of revenue, lost calls or budget follows from these proxies. 80–100 enters demo review when budgeted, 65–79 enters copy review, 45–64 stays in research and below 45 is rejected. Both review paths require pilot scope and a checked pending draft. Suppression, source conflicts, changed records, prior holds and existing opportunities take priority over ranking. Resolve holds manually and recheck current sources. Never use a historical database to bypass suppression.

Screened copies enforce the daily check in campaign, draft preparation, review and CRM eligibility. Use the original operational database to collect new research or reconcile live changes and rescreen before relying on any prior decision. A fresh copy replaces only the cloned daily screening table. The original stays intact. Independent audits, human approval, a verified sender, an opt-out mechanism and current contact checks are still required before external action. There is no outbound operation in the board.

funnel.summary counts distinct historical positive replies, scheduled demos and held demos in the local sales journal. Research-only candidates are outside this denominator. funnel.financials accepts independently vetted aggregate amounts in cents for the same period. It calculates acquisition cost per new paid customer, gross margin and opening-cohort churn. Missing amounts and undefined ratios remain unknown. Pending stages and sandbox payments cannot confirm any cash.

## Section 7 • Private receptionist factory

This factory runs locally on a Mac or Linux machine with Python 3.10+ and time zone data. It uses no model calls, voice provider, service credentials or network connections. The portable kit runs on the standard library. The full sales workbench still uses the project environment.

### First rehearsal

Run from the pilot directory. Use a new private directory outside the repository. Both generators refuse to overwrite an existing file.

```sh
umask 077
workspace=$(mktemp -d "$HOME/RileyReview.XXXXXX")
python3 intake.py "$workspace/Riley-Factory.html"
python3 factory_kit.py "$workspace/Riley-Factory-Kit.zip"
cd "$workspace"
unzip -q Riley-Factory-Kit.zip
shasum -a 256 -c SHA256SUMS
python3 Riley.pyz
```

Select a fictional business. Try a verified FAQ, hours, an unknown question and a transfer. This is a deterministic text rehearsal. It makes no calls, trains no model and records no conversation. The form shows what you type and can save the input file locally. The Python program performs the authoritative checks.

### Review a business

1. The operator assigns a unique business ID in a trusted register. Never use data from a caller or the form itself to select the workspace. Use one owner-only account on an encrypted device. Keep each customer file separate.
2. Start with the blank form. Use public facts approved by the business, one opening interval per open day, local time zone, services, service area, 1–30 FAQs, urgent issues, one intake question and voice style. Closed days are null. Earlier closing means overnight. Only the symbolic office destination and request-only booking preference are supported. Both stay disabled. Do not enter customer data, names of individuals, numbers, addresses, keys, links or external instructions. Screen the business facts manually. Pattern checks cannot catch every unsafe phrase.
3. Download the profile and choose custom in the kit. Review the complete output, including first message, knowledge, requested and effective controls and test results. Leave the save prompt blank until the business and owner have independently reviewed the same fingerprint. Keep original evidence in a separate protected register. Enter the references only after verifying both. A fingerprint detects a mismatch. The program cannot identify signers or verify payment.
4. The kit saves one local database per business under ~/.riley-drafts. Export only the reviewed version into that business folder. Each archive contains profile.json, knowledge.json, agent.json, qa.json and release.json with SHA-256 checksums. Files contain readable facts. Never publish them, upload them to this repository or hand a combined folder to a customer.

### Scripted operation

Use the portable program or substitute the repository's factory.py. Run these examples in a fresh private directory with the selected profile and kit. Replace BUSINESS with the assigned ID and use a fresh filename for each review. The preparation command prints the review copy to the terminal and writes a blank review record to standard output.

```sh
umask 077
python3 Riley.pyz prepare BUSINESS profile.json > review-v1.json
# After independent approval, enter business_review and owner_review in the review file.
# Each is review- followed by 4 to 40 lowercase letters, digits or hyphens.
python3 Riley.pyz build BUSINESS profile.json review-v1.json --expected 0
python3 Riley.pyz inspect BUSINESS
python3 Riley.pyz ask BUSINESS 'What are your hours?'
python3 Riley.pyz export BUSINESS
python3 Riley.pyz history BUSINESS
```

Versions start at 1. Use the next unused version for an edit and the latest journal sequence for --expected. A repeated identical build returns the prior success without another write. Concurrent or conflicting edits, invalid review references and changed facts stop the build. A changed business name requires an operator review of the assigned workspace. Never silently move a profile to a new business.

### Recovery and launch boundary

A rollback selects an earlier version and keeps the full history. Inspect that version first and get an explicit rollback review. For example, to go from version 2 back to 1 at sequence 2, substitute the exact older digest and the separate approval reference.

```sh
python3 Riley.pyz inspect BUSINESS --version 1
python3 Riley.pyz rollback BUSINESS 1 DIGEST --expected 2 --approval REVIEW
python3 Riley.pyz history BUSINESS
```

Recheck the greeting and FAQs. The next new profile in this example uses version 3 and expected sequence 3. The journal chains checksums and compares a separate head record in the same transaction. This detects accidental corruption and a missing final event. A disk administrator can still rewrite or replace the entire store. Keep an encrypted backup and a separate review register. On a timeout, inspect history before retrying. Hold inconsistent data for manual reconciliation. Never reset the database to clear a failed check. Keep the exact kit version with each review. A code or policy change that alters the output requires migration and fresh review.

The sales workbench also generates this package in memory after its own lead, terms and synthetic receipt checks. Those fixtures cannot authorize storage or activation. The factory rebuilds the artifact before use and checks 19 simulator conditions and 14 package conditions. Tests cover hours and overnight rollover, unknowns, unsafe requests, consent, privacy, emergency precedence, failed operations, disabled transfers and booking, binding, tampering, duplicate writes and rollback. Run the full suite and the four-industry rehearsal after changes.

No production activation operation exists here. Real service requires verified settlement, customer and owner approval, isolated hosted access, provisioned voice and destinations, privacy and recording review, independent live-quality checks, monitored recovery and explicit release authorization. Never inherit provider IDs, store data or routing from the original receptionist.
