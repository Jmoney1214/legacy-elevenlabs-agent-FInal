# Riley integration and release checklist

Start with the six-tool release at 114ced3 on de. This branch adds two opt-in waitlist guards and an isolated 14-tool **local rehearsal**. The ordinary Worker still registers six tools. The rehearsal has its own entry point and no provider setup or deployment script. Keep the live number, setup and production database unchanged during this review.

## Run the local checks

Use a disposable checkout with Node 24 and no provider secrets.

```sh
npm ci --ignore-scripts
npm run check
npm run test:rehearsal
```

The suite uses synthetic records, an in-process HTTP adapter and embedded PostgreSQL. Expected failures include unknown-tool messages from the six-tool build and injected network outages. All tests must pass. The tests do not verify live PostgREST, provider routing or concurrency across independent database connections. Never run the setup or live smoke scripts for these checks.

## What the rehearsal connects

- `src/staging/index.ts` dispatches the original six through the existing Worker, plus eight adapted handlers. It rejects mismatched body and URL names. It excludes the end-of-call route and clears forwarding credentials. `src/staging/manifest.ts` builds a local review contract from the six baseline schemas and eight additions. It does not publish to ElevenLabs.
- The harness supplies STAGE_ENABLED=1, an explicit comma-separated STAGE_TOOLS list, a test STAGE_SECRET checked against x-webhook-secret, STAGE_KEY and a separate STAGE_RPC_TOKEN with the riley_rehearsal role. STAGE_ORIGIN accepts only a loopback gateway with the /rest/v1 prefix or the intercepted db.invalid test host. No production bindings are inherited. Use synthetic data only.
- `staging/008-rehearsal.sql` is a disposable replacement for the conflicting V2 schema. See tests/rehearsal.mjs for fixture prerequisites. Provision short-lived random session tokens outside the model and pass x-stage-session through the trusted test harness. Sessions accept reserved fictional phone numbers. This simulates ownership for one session. A real identity verification and cross-call recovery flow is still required.
- The intake queue deduplicates identical normalized details within a session. Changed details create a separate entry. One pickup draft per session uses sorted item IDs, positive quantities, database prices and stock, with no automatic discount. Use IDs from test fixtures or pairing results. Changing a draft requires staff review. No stock is reserved. One explicitly seeded slot can be assigned to one draft. Only a payment preview is recorded per draft. No alerts, payment links, charges, texts or actual bookings are sent.
- Keep the private setup and knowledge files out of this repository. The earlier helper lacks the insert-only waitlist path, its schema assumes numeric customer IDs, and its setup can continue after upload failures. Confirm hours, pricing, consent, transfers, all six knowledge files and built-ins separately before any provider change.

## Compare outside production

Use an isolated checkout of this branch. Pass the path of the earlier 14-tool checkout first, and optionally a different final checkout second.

```sh
node scripts/compare-v2.mjs "$HOME/11labsvoiceagent"
```

The script never runs the candidate. With `--bundle` it writes a private review JSON in a new directory under the user's home. It includes eight new handlers, four knowledge files, the candidate 005 SQL and six reference files (dispatcher, types, database helper, agent configuration, setup and prompt). It excludes deployment configuration, environment files, Git history, customer exports and dependencies. Inspect locally for sensitive material before transferring privately. Do not commit the JSON, credentials, personal data or unreviewed business knowledge to a public repo. Check any missing imports separately. Preserve both originals.

## Waitlist safety

1. Apply 006 and then staging/007-pending-waitlist.sql to a disposable database matching the existing restock table with the notes column. Verify the exact PostgREST role can insert without returning rows, schema reload completes, duplicate errors name the expected index and current readers tolerate a new nullable column. The two partial unique indexes exclude old rows. Lock timeout aborts instead of waiting indefinitely. Do not run the entire historical migration chain.
2. Deploy a separate Worker for testing, no live number or customer data, with its own test database, authenticated webhooks and all outbound dispatch disabled. With WAITLIST_REPLAY_GUARD unset, writes have the current shape. Set it to 1 only on the test Worker after the schema is ready.
3. The key covers canonical phone, product, notes and available conversation/tool call IDs. Changed quantity or size in notes is a new request. A stable event key persists after notification. With no IDs, only an identical pending signup conflicts until notified becomes true. Names do not distinguish signups. With only 006, changing or missing IDs can cause duplicates. After 007, enable WAITLIST_PENDING_GUARD=1 alongside WAITLIST_REPLAY_GUARD=1. This adds one pending key for the same normalized phone, product and notes across IDs. Only newly guarded rows participate. Once notified, only the originally stored event ID remains protected against a late replay. There is no backfill or automatic deletion. Validate real redacted request shapes. Confirm the staff notification process actually closes pending rows. Never reuse this policy for payments.
4. Require one durable record from concurrent retries, a new signup after notification for ID-less calls, honest feedback on database failure, and no duplicate downstream alert. Never treat a missing column, unrelated constraint or transport failure as a replay. Test all six routes and record baseline latency, error rates and transfer outcomes. The local PostgreSQL test serializes database operations. Also test true multi-connection concurrency in staging.
5. After explicit release approval, capture the previous Worker revision and bindings, deploy schema first, verify old-client behavior, then deploy with guard disabled. Enable only after checking the schema and routing. During cutover avoid mixing guarded and unguarded writers. Roll back by disabling the guard or restoring the prior Worker. Leave the additive column and indexes in place. Disabling stops deduplication. Do not delete historical rows or replay unconfirmed events blindly.

## Release gates for the eight additions

Keep the final dispatcher, successful insert-only waitlist handling, inventory RPC argument, phone normalization and customer fallback. Retain the two current knowledge documents. Merge the four additional files only after business review. Avoid replacing the full setup configuration. The current uploader explicitly names two documents. Make uploads fail closed and verify tool IDs, auth headers, voice and routing against a separate test agent before changing any prompt. Compare both sources for the existing six handlers. Test UUID customer identity and table availability before trusting preference or call logging writes.

| Stage | Candidate | Dependencies and test for release |
| --- | --- | --- |
| 1 | find_pairing | Curated pairing knowledge plus verified inventory. No zero-price quotes or invented availability. |
| 2 | request_callback | Validated contact and purpose. Persist once before acknowledgement, send one queued alert. |
| 2 | book_event_consultation | Event intake and staff queue. Promise a confirmed slot only with an actual booking. |
| 3 | verify_age | Record the required checks per session. No automatic fulfillment from a verbal claim alone. |
| 4 | place_order | Verified item IDs, prices, availability, fulfillment rules and approved discount policy. One order per confirmed cart version. |
| 4 | check_order_status | Require verified customer ownership and return minimal information. Deny cross-customer access. |
| 5 | schedule_pickup | Owner-approved hours, local time and overnight boundaries. Reserve atomically and test capacity races. |
| 6 | send_payment_link | Test-mode payments and simulated messaging first. Bind to verified order, recipient and amount. Reuse the same checkout on retry and deduplicate SMS dispatch separately. |

Never replace 005-restock-interest-notes.sql or apply the earlier V2 migration. Keep the rehearsal schema out of production. Reconcile real UUID foreign keys, role permissions, row policies, verified caller identity, item ID mapping, payment state and rollback before building the production adapter. Call logs, post-call automations and staff alerts need independent durable event keys with verified downstream acknowledgement. Current baseline mocks do not prove those writes succeed against the target schema. Require owner approval for each promotion.

## Supabase staging preparation

Run `npm run stage:prepare` to write a fresh, unlinked Supabase CLI directory under the system temporary folder. This command only writes files. The generated migration includes synthetic fixtures, 006, 007 and 008. It aborts on a nonempty public schema. Never link it to an existing project or run it against a live database. The local config reserves ports 57320–57322. A full local Supabase stack requires the Supabase CLI and Docker. Use only the newly generated directory for that stack.

Run `npm run test:postgrest` from the repository root as a non-root user on Linux with Node 24, PostgreSQL 17 (initdb, pg_ctl and postgres) and PostgREST on PATH. The test creates a temporary cluster listening only on loopback with SCRAM authentication, loads the exact generated SQL, verifies role restrictions and tests all 14 Worker routes. A local proxy removes the Supabase gateway prefix. It generates temporary credentials, never reads a project URL and shuts down both test servers on completion. The release checks still need the full gateway, a separate test identity and an approved isolated Supabase project. The synthetic schema deliberately models numeric customer IDs used by the six original tools. It is unsuitable for the live UUID schema.

The staging dispatcher requires a top-level conversation_id for log_caller. It passes the ID through to the original handler, checks the response and disables external forwarding. This fixture enforces unique conversation IDs. A logging error requires reconciliation. No live call logging or automation behavior is changed.
