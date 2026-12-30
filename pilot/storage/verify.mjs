// Run from pilot/ with Python venv, initdb and pg_ctl on PATH. Never use an existing database.
import assert from "node:assert/strict";
import {execFileSync} from "node:child_process";
import {randomBytes} from "node:crypto";
import {createServer} from "node:net";
import {once} from "node:events";
import {mkdtemp,readFile,rm,writeFile} from "node:fs/promises";
import {Client} from "pg";
import {append} from "./append.mjs";

const clean = {PATH:process.env.PATH,LD_LIBRARY_PATH:process.env.LD_LIBRARY_PATH,LANG:"C"};
function run(bin,...args) {
  return execFileSync(bin,args,{env:clean,encoding:"utf8",stdio:["ignore","pipe","inherit"]});
}
const inputs = JSON.parse(run("python","-c",`
from contextlib import closing
import json, architecture, sales
from storage.snapshot import task_rows, event
with closing(sales.open_store(":memory:")) as db:
    reports=architecture.synthetic_batch(architecture.Workbench(db,"2026-12-29"))
    print(json.dumps([dict(tasks=task_rows(db,r["id"]), events=[
        event(r["id"],"test-"+k,k,r["auditor"],"private fixture")
        for k in ("decision","evidence","cost","suppression")]) for r in reports[:2]]))
`));
const [a,b] = inputs;
for (const x of inputs) {
  assert.equal(x.tasks.length,6);
  assert.match(x.tasks[0].tenant_id,/^qa-[a-p]{24}$/);
  assert.doesNotMatch(JSON.stringify(x),/fictional|example|private fixture|407555|https:/i);
}
const probe=createServer();
probe.listen(0,"127.0.0.1");
await once(probe,"listening");
const port=probe.address().port;
await new Promise(resolve=>probe.close(resolve));
const passwords=new Map();
function ephemeral(user) {
  if (!passwords.has(user)) passwords.set(user,randomBytes(32).toString("hex"));
  return passwords.get(user);
}
const root = await mkdtemp("/tmp/riley-sales-");
const data = root+"/pg";
const clients = [];
let started=false;
async function connect(user) {
  const c = new Client({host:"127.0.0.1", port, user, password:ephemeral(user), database:"postgres", ssl:false});
  await c.connect();
  clients.push(c);
  return c;
}
try {
  await writeFile(root+"/pw",ephemeral("postgres")+"\n",{mode:0o600});
  run("initdb","-D",data,"-U","postgres","-E","UTF8","--locale=C","--auth=scram-sha-256","--pwfile="+root+"/pw");
  try {run("pg_ctl","-D",data,"-l",root+"/pg.log","-o",
      "-c listen_addresses=127.0.0.1 -c unix_socket_directories='' -p "+port,"-w","start");} catch(e){console.error(await readFile(root+"/pg.log","utf8")); throw e;}
  started=true;
  const admin=await connect("postgres");
  const sql=await readFile(new URL("./001_sales.sql",import.meta.url),"utf8");
  await admin.query(sql);
  const tenant=async x=>{
    const role=x.tasks[0].tenant_id;
    await admin.query(`create role "${role}" login nosuperuser nobypassrls password '${ephemeral(role)}';
      grant usage on schema riley_sales to "${role}";
      grant execute on function riley_sales.tenant_for(text) to "${role}";
      grant select,insert on riley_sales.tasks, riley_sales.events to "${role}";`);
    return connect(role);
  };
  const one=await tenant(a), two=await tenant(b);
  const peer=await connect(a.tasks[0].tenant_id);
  for (const task of a.tasks) assert.equal(await append(one,"tasks",task),"inserted");
  await admin.query(sql); // reapply with data and grants
  for (const task of a.tasks) assert.equal(await append(one,"tasks",task),"replay");
  const count=async (c,table)=>(await c.query("select count(*)::int n from riley_sales."+table)).rows[0].n;
  assert.equal(await count(two,"tasks"),0);
  await assert.rejects(append(two,"tasks",a.tasks[0]), {code:"42501"});
  await assert.rejects(append(two,"tasks",{...a.tasks[0],tenant_id:b.tasks[0].tenant_id}),{code:"23514"});
  await assert.rejects(append(one,"tasks",{...a.tasks[0],budget_cents:1}),{code:"23514"});
  await assert.rejects(append(one,"tasks",{...a.tasks[0],result_ref:"0".repeat(64)}),/collision/);
  for (const evt of a.events) {
    const outcomes=await Promise.all([append(one,"events",evt),append(peer,"events",evt)]);
    assert.deepEqual(outcomes.sort(),["inserted","replay"]);
  }
  await assert.rejects(append(one,"events",{...a.events[2],cost_cents:1}),/collision/);
  await assert.rejects(append(two,"events",a.events[0]),{code:"42501"});
  assert.equal(await count(two,"events"),0);
  await append(two,"events",b.events[0]);
  assert.equal(await count(one,"events"),4);
  await assert.rejects(one.query("delete from riley_sales.events"),{code:"42501"});
  await assert.rejects(one.query("update riley_sales.tasks set status='completed'"),{code:"42501"});
  await admin.query(`create role anon login password '${ephemeral("anon")}'`);
  const anon=await connect("anon");
  await assert.rejects(count(anon,"tasks"),{code:"42501"});
  console.log("PASS", (await admin.query("show server_version")).rows[0].server_version,
    "migration x2, 6 SQLite tasks + replays, two tenants, four concurrent event pairs, collision and privilege checks");
} finally {
  await Promise.all(clients.map(c=>c.end()));
  if (started) run("pg_ctl","-D",data,"-m","fast","-w","stop");
  await rm(root,{recursive:true,force:true});
}
