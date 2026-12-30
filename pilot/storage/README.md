# Private staging receipts

This is an optional PostgreSQL mirror of completed local work. The SQLite pilot remains authoritative for current holds, opt-outs and operational state. The mirror stores fingerprints, never raw bodies, contact records, proof of payment or permission to send. Losing the working database cannot be repaired from these summaries.

## Reproduce the isolated test

From the pilot directory, activate the project virtual environment with its Python dependencies and install the repository's Node dependencies. Put PostgreSQL 17's initdb and pg_ctl on PATH. Run as an unprivileged user.

```sh
node storage/verify.mjs
```

The verifier builds fictional SQLite records, starts fresh PostgreSQL on a loopback port with temporary authentication, applies the migration twice and exercises isolation, replay, conflicts and append permissions. It shuts down the test cluster and removes its temporary directory. It has no hosted database input.

## Interface for future staging

1. Use only an approved, empty, dedicated sales staging database. Review the SQL as administrator before applying. Keep the private schema out of the Data API. The migration grants no access to application users. Stay offline until there is separate capacity.
2. Provision a dedicated restricted database principal for each tenant with the exact slug from fulfillment.tenant_for. Grant only usage on riley_sales, execute on riley_sales.tenant_for(text) and select, insert on riley_sales.tasks and riley_sales.events. Do not grant schema creation, ownership, bypass-RLS, administrative privileges or membership in other tenants' roles. Do not use shared anonymous or service credentials. Validate hosted default grants and effective privileges separately. The verifier demonstrates test-only grants.
3. In Python, call storage.snapshot.task_rows(db, lead_id). Send only those dictionaries through a private server-side adapter. For an event use storage.snapshot.event with an immutable, namespaced source key such as an originating journal identifier, a kind, the evidence and its result. Use integer USD cents for observed costs. The pilot's task budget stays zero. A suppression event records a decision only. Enforce the actual refusal immediately in the primary local database.
4. In Node, call append(client, "tasks", row) or append(client, "events", event) on a tenant-bound pg Client. Use a READ COMMITTED transaction for a whole task bundle. Commit inserted or identical replay outcomes, roll back and investigate changed payloads or missing rows. Retry transient problems with the same source keys. No automatic publishing, credential lookup or background synchronization is installed.

The migration assumes a dedicated schema controlled by its trusted owner. On rollback disable the adapter and revoke writer privileges. Preserve receipts, suppressions and the current private SQLite backup. Never reset a shared database to rerun the test.
