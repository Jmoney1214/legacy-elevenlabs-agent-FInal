// Writes a new unlinked, local-only Supabase CLI project. Never runs CLI commands.
import { readFile, writeFile, mkdir, mkdtemp } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
const root=await mkdtemp(join(tmpdir(),"riley-local-"));
const dir=join(root,"supabase");
await mkdir(join(dir,"migrations"),{recursive:true});
const sql=await Promise.all([
  "./000-synthetic.sql","../migrations/006-waitlist-replay.sql","./007-pending-waitlist.sql","./008-rehearsal.sql"
].map(file=>readFile(new URL(file,import.meta.url),"utf8")));
const combined=sql.map(s=>s.replace(/^BEGIN;$/m,"").replace(/^COMMIT;$/m,"")).join("\n");
if(/^(BEGIN|COMMIT);$/m.test(combined)) throw Error("Check transaction boundaries");
await writeFile(join(dir,"config.toml"),`project_id = "${root.split("/").pop().toLowerCase()}"
[api]
enabled = true
port = 57321
schemas = ["public"]
[db]
port = 57322
shadow_port = 57320
major_version = 17
[studio]
enabled = false
[auth]
enabled = false
[storage]
enabled = false
[realtime]
enabled = false
[analytics]
enabled = false
`);
await writeFile(join(dir,"migrations","20261229000100_synthetic.sql"),combined);
console.log(root);
