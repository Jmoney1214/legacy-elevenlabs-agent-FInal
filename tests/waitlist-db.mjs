// Run via node --import tsx tests/waitlist-db.mjs after installing PGlite in a disposable checkout.
// Real Hono dispatch and PostgreSQL indexes. An in-memory adapter stands in for PostgREST.
import { PGlite } from "@electric-sql/pglite";
import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import app from "../src/worker/index.ts";

const db = new PGlite();
await db.exec(`
 CREATE TABLE public.restock_interest (
   id uuid PRIMARY KEY DEFAULT gen_random_uuid(), customer_phone text, customer_name text,
   product_requested text, notified boolean DEFAULT false, created_at timestamptz DEFAULT now(), notes text
 );
 INSERT INTO public.restock_interest (customer_phone, product_requested) VALUES
   ('legacy','Original'),('legacy','Original');
 CREATE ROLE test_writer;
 ALTER TABLE public.restock_interest ENABLE ROW LEVEL SECURITY;
 GRANT INSERT ON public.restock_interest TO test_writer;
 CREATE POLICY allow_insert ON public.restock_interest FOR INSERT TO test_writer WITH CHECK (true);
`);
const migration = await readFile(new URL('../migrations/006-waitlist-replay.sql',import.meta.url),'utf8');
await db.exec(migration);
await db.exec(await readFile(new URL('../staging/007-pending-waitlist.sql',import.meta.url),'utf8'));
const original = globalThis.fetch;
const count = async () => (await db.query('SELECT count(*)::int AS n FROM public.restock_interest')).rows[0].n;
const request = {phone:"4075550142",product_name:"Mock product",notes:"2 bottles"};
const env = {SUPABASE_URL:"https://db.invalid",SUPABASE_ANON_KEY:"fake",WEBHOOK_SECRET:"test",WAITLIST_REPLAY_GUARD:"1"};
let conflicts = 0;
globalThis.fetch = async (url,init) => {
  assert.equal(String(url),'https://db.invalid/rest/v1/restock_interest');
  assert.equal(init.method,'POST');
  assert.equal(new Headers(init.headers).get('Prefer'),'return=minimal');
  const b=JSON.parse(init.body);
  try {
    await db.transaction(async tx=>{
      await tx.exec("SET LOCAL ROLE test_writer");
      const keyed = Object.hasOwn(b,'riley_request_key');
      const args=[b.customer_phone,b.customer_name,b.product_requested,b.notes];
      if(keyed) args.push(b.riley_request_key);
      const pending = Object.hasOwn(b,'riley_pending_key');
      if(pending) args.push(b.riley_pending_key);
      await tx.query('INSERT INTO public.restock_interest (customer_phone, customer_name, product_requested, notes'+
        (keyed?',riley_request_key':'')+(pending?',riley_pending_key':'')+') VALUES ($1,$2,$3,$4'+
        (keyed?',$5':'')+(pending?',$6':'')+')',args);
    });
    return new Response(null,{status:201});
  } catch(e) {
    if(e.code!=='23505') throw e;
    conflicts++;
    return Response.json({code:e.code,message:e.message},{status:409});
  }
};
async function run(payload,settings=env){
  const res=await app.request('/tools/add_to_waitlist',{method:'POST',
    headers:{'Content-Type':'application/json','x-webhook-secret':'test'},
    body:JSON.stringify(payload)},settings);
  assert.equal(res.status,200);
  return (await res.json()).result;
}
try {
  assert.equal(await count(),2);
  const batch = await Promise.all(Array.from({length:20},(_,i)=>run(
    i%2 ? {parameters:request,tool_call_id:'A'} : {...request,tool_call_id:'A'})));
  assert.equal(batch.filter(s=>s.includes('been added')).length,1);
  assert.equal(batch.filter(s=>s.includes('already received')).length,19);
  assert.equal(await count(),3);
  assert.match(await run(request),/been added/);
  assert.match(await run({...request,product_name:'  MOCK   product'}),/already received/);
  assert.equal(await count(),4);
  await db.exec('UPDATE public.restock_interest SET notified=true WHERE riley_request_key IS NOT NULL');
  assert.match(await run({...request,tool_call_id:'A'}),/already received/);
  assert.match(await run(request),/been added/);
  assert.match(await run({...request,notes:'3 bottles'}),/been added/);
  assert.equal(await count(),6);
  assert.equal(conflicts,21);
  assert.match(await run(request,{...env,WAITLIST_REPLAY_GUARD:'0'}),/been added/);
  assert.equal(await count(),7);
  assert.equal((await db.query("SELECT id FROM public.restock_interest WHERE customer_phone='legacy'")).rows.length,2);
  const both={...env,WAITLIST_PENDING_GUARD:'1'};
  const item={...request,product_name:'New sample'};
  const results=await Promise.all(Array.from({length:20},(_,i)=>run(i%2
    ? {parameters:item,conversation_id:'stage',tool_call_id:String(i)}
    : {...item,phone:'+1 407-555-0142',product_name:'  NEW   sample '},both)));
  assert.equal(results.filter(s=>s.includes('already received')).length,19);
  assert.equal(await count(),8);
  assert.match(await run({...item,notes:'other size'},both),/been added/);
  assert.equal(await count(),9);
  await db.exec('UPDATE public.restock_interest SET notified=true WHERE riley_pending_key IS NOT NULL');
  assert.match(await run(item,both),/been added/);
  assert.equal(await count(),10);
  console.log('PASS: 20 mixed missing and changing IDs -> 1 pending row. Changed notes and renewal preserved.');
  console.log('PASS: 20 same-event submissions -> 1 row. Pending replay, new signup, changes, legacy rows and flag off verified.');
}finally{globalThis.fetch=original;await db.close()}
