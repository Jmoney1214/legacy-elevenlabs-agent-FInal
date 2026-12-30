// Caller supplies a single, tenant-scoped pg Client. No pool, URLs or credential lookup.
import { isDeepStrictEqual } from "node:util";

export async function append(client, table, item) {
  const fields = ["tenant_id","lead_id","evidence_ref","result_ref"];
  if (table === "tasks") fields.push("task_id","parent_id","role","dependencies","status","retry_count","budget_cents");
  else if (table === "events") fields.push("event_id","kind","cost_cents");
  else throw Error("unknown staging table");
  const key = table === "tasks" ? "task_id" : "event_id";
  if (!isDeepStrictEqual(Object.keys(item).sort(), [...fields].sort())) throw Error("invalid fields");
  const cents = table === "tasks" ? item.budget_cents : item.cost_cents;
  if (!Number.isSafeInteger(cents) || cents < 0) throw Error("invalid cents");
  const values = fields.map(k => item[k]);
  const result = await client.query(
    `insert into riley_sales.${table} (${fields.join(",")})
     values (${fields.map((_,i)=>"$"+(i+1)).join(",")}) on conflict (tenant_id,${key}) do nothing`,
    values);
  if (result.rowCount === 1) return "inserted";
  // A separate READ COMMITTED statement can see a concurrent winner after a unique-key wait.
  const prior = await client.query(
    `select to_jsonb(t) - 'created_at' as entry from riley_sales.${table} t
      where tenant_id=$1 and ${key}=$2`, [item.tenant_id,item[key]]);
  if (!isDeepStrictEqual(prior.rows[0]?.entry, item)) throw Error("event collision or missing row");
  return "replay";
}
