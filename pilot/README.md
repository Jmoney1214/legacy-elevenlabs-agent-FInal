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
