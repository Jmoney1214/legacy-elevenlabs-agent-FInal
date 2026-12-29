# Riley integration and release checklist

Start with the six-tool release at 114ced3 on de. This review adds a **disabled** waitlist guard. It does not register any additional tool, publish an agent, migrate a database or change the live number. The eight other tools are specified in a separate V2 inventory. Their exact implementations require local review.

## Compare outside production

Use an isolated checkout of this branch. Pass the path of the earlier 14-tool checkout first, and optionally a different final checkout second.

```sh
node scripts/compare-v2.mjs "$HOME/11labsvoiceagent"
```

The script never runs the candidate. With `--bundle` it writes a private review JSON in a new directory under the user's home. It includes eight new handlers, four knowledge files, the candidate 005 SQL and six reference files (dispatcher, types, database helper, agent configuration, setup and prompt). It excludes deployment configuration, environment files, Git history, customer exports and dependencies. Inspect locally for sensitive material before transferring privately. Do not commit the JSON, credentials, personal data or unreviewed business knowledge to a public repo. Check any missing imports separately. Preserve both originals.

## Waitlist safety

1. Apply only 006 to a disposable database matching the existing restock table with the notes column. Verify the exact PostgREST role can insert without returning rows, schema reload completes, duplicate errors name the expected index and current readers tolerate a new nullable column. The two partial unique indexes exclude old rows. Lock timeout aborts instead of waiting indefinitely. Do not run the entire historical migration chain.
2. Deploy a separate Worker for testing, no live number or customer data, with its own test database, authenticated webhooks and all outbound dispatch disabled. With WAITLIST_REPLAY_GUARD unset, writes have the current shape. Set it to 1 only on the test Worker after the schema is ready.
3. The key covers canonical phone, product, notes and available conversation/tool call IDs. Changed quantity or size in notes is a new request. A stable event key persists after notification. With no IDs, only an identical pending signup conflicts until notified becomes true. Names do not distinguish signups. If providers change or omit IDs between attempts, keys can differ. Validate real redacted request shapes. Confirm the staff notification process actually closes pending rows. Never reuse this policy for payments.
4. Require one durable record from concurrent retries, a new signup after notification for ID-less calls, honest feedback on database failure, and no duplicate downstream alert. Never treat a missing column, unrelated constraint or transport failure as a replay. Test all six routes and record baseline latency, error rates and transfer outcomes. The local PostgreSQL test serializes database operations. Also test true multi-connection concurrency in staging.
5. After explicit release approval, capture the previous Worker revision and bindings, deploy schema first, verify old-client behavior, then deploy with guard disabled. Enable only after checking the schema and routing. During cutover avoid mixing guarded and unguarded writers. Roll back by disabling the guard or restoring the prior Worker. Leave the additive column and indexes in place. Disabling stops deduplication. Do not delete historical rows or replay unconfirmed events blindly.

## Port the other eight in separate changes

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

Rework the candidate 005-v2-tables.sql as reviewed changes numbered 007 or later. Never replace 005-restock-interest-notes.sql. Check UUID foreign keys, waitlist columns, constraints, least privilege, row policies and rollback for each change. Keep new handlers out of both the Worker registry and ElevenLabs tool list until enabled per tool in staging. Reject calls to disabled tools. Keep test and production identities separate. Independently test timeouts, retry after commit, partial failures, provider outages and human fallback. Approve each promotion separately. A duplicated call log, n8n delivery, or future payment is a separate operation requiring its own durable event key.

## Reproduce in a disposable checkout

```sh
npm ci --ignore-scripts
npm run check
node --import tsx --test src/worker/tools/add-to-waitlist.test.ts tests/registered-tools.mjs
npm install --no-save --package-lock=false --ignore-scripts @electric-sql/pglite@0.6.4
node --import tsx tests/waitlist-db.mjs
```

These tests do not call providers. The PostgreSQL test uses a synthetic schema, a write-only role, the actual SQL migration and a local HTTP adapter. It does not validate real PostgREST responses. Do not use the live smoke-test or setup scripts for these checks.
