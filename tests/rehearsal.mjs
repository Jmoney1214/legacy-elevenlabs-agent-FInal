import {test,before,after} from "node:test";
import assert from "node:assert/strict";
import {readFile} from "node:fs/promises";
import {PGlite} from "@electric-sql/pglite";
import app,{routes} from "../src/staging/index.ts";
import live from "../src/worker/index.ts";
import {rehearsalManifest} from "../src/staging/manifest.ts";
process.env.WORKER_URL="https://local.invalid";
const {agentConfig}=await import("../src/setup/agent-config.ts");
const db=new PGlite();
const orig=globalThis.fetch;
const phone="4075550142";
const env={STAGE_ENABLED:"1",STAGE_SECRET:"test",STAGE_ORIGIN:"https://db.invalid",
  STAGE_KEY:"sample",STAGE_RPC_TOKEN:"test-role",STAGE_TOOLS:routes.join(",")};
const sql=async (stmt,args=[]) => (await db.query(stmt,args)).rows;
const count=async table => (await sql("select count(*)::int n from riley_stage."+table))[0].n;
const slot="2099-01-03T13:00:00-05:00";
let a,b,timeout=false,down=false;
const unexpected=[];
before(async()=>{
  await db.exec(`
    CREATE ROLE riley_rehearsal;
    CREATE ROLE anon;
    CREATE TABLE inventory(item_id text primary key,description text,category text,price numeric,
      qoh integer,in_stock boolean,is_allocated boolean);
    INSERT INTO inventory VALUES
      ('a','Test Cabernet','red wine',23.95,10,true,false),
      ('b','Zero','red wine',0,1,true,false),('c','Sold','red wine',10,0,false,false),
      ('d','Restricted','red wine',19,3,true,true),('e','Costly','red wine',80,5,true,false);
  `);
  await db.exec(await readFile(new URL("../staging/008-rehearsal.sql",import.meta.url),"utf8"));
  [a,b]=(await sql("insert into riley_stage.sessions(phone) values($1),($1) returning token",["+1"+phone])).map(s=>s.token);
  await sql("insert into riley_stage.slots values ($1)",[slot]);
  globalThis.fetch=async (url,init)=>{
    const loc=new URL(url);
    const path=loc.pathname.split("/").pop();
    if(loc.origin!==env.STAGE_ORIGIN || !["inventory","riley_stage_action"].includes(path)){
      unexpected.push(path); throw Error("Unapproved route");
    }
    if (down) return new Response(null,{status:503});
    if (path==="inventory") {
      const rows=await sql("select *,price::float8 price from inventory");
      return Response.json(rows);
    }
    assert.equal(init.headers.Authorization,"Bearer test-role");
    const {p_session,p_action,p_data}=JSON.parse(init.body);
    const result=await db.transaction(async tx=>{
      await tx.exec("set local role riley_rehearsal");
      const {rows}=await tx.query("select public.riley_stage_action($1,$2,$3::jsonb) as reply",
        [p_session,p_action,JSON.stringify(p_data)]);
      return rows[0].reply;
    });
    if(timeout){timeout=false;throw Error("lost acknowledgement");}
    return Response.json(result);
  };
});
after(async()=>{globalThis.fetch=orig;await db.close();assert.deepEqual(unexpected,[]);});
async function call(name,p,token=a,status=200,settings=env,secret="test") {
  const res=await app.request("/tools/"+name,{method:"POST",headers:{
    "x-webhook-secret":secret,"x-stage-session":token,"content-type":"application/json"
  },body:JSON.stringify(p)},settings);
  assert.equal(res.status,status,name);
  return res.json();
}
const callback={phone,topic:"Stock question"};
const yes={phone,attested_over_21:true};
const cart={phone,items:[{item_id:"a",quantity:2,unit_price_cents:1}],confirmed:true,fulfillment:"pickup"};
test("14 distinct route contracts, no staging extension in baseline",async()=>{
  const base=agentConfig.conversation_config.agent.prompt.tools;
  const manifest=rehearsalManifest(base);
  assert.equal(base.length,6);
  assert.equal(manifest.tools.length,14);
  assert.throws(()=>rehearsalManifest([...base,base[0]]));
  for(const {name,path} of manifest.tools.slice(6)){
    const res=await live.request(path,{method:"POST",body:"{}"},{WEBHOOK_SECRET:"",...env});
    assert.match((await res.json()).result,/can't perform/,name);
  }
});
test("stage closed by default, bad auth, mislabeled routes and remote DB rejected",async()=>{
  await call("request_callback",callback,a,503,{});
  await call("request_callback",callback,a,503,{...env,STAGE_ORIGIN:"https://prod.example"});
  await call("request_callback",callback,a,401,env,"wrong");
  await call("request_callback",callback,"",403);
  await call("request_callback",callback,a,404,{...env,STAGE_TOOLS:"find_pairing"});
  await call("find_pairing",{tool_name:"place_order"},a,400);
  await call("check_inventory",{tool_name:"send_payment_link"},a,400);
  await call("constructor",{},a,404);
  assert.equal(await count("intake"),0);
});
test("pairing drops zero, unavailable, expensive, restricted and duplicate products",async()=>{
  const {result}=await call("find_pairing",{food:"steak",budget:25});
  assert.equal(result.match(/Test Cabernet/g)?.length,1);
  assert.doesNotMatch(result,/Restricted|Zero|Costly|Sold/);
  assert.match((await call("find_pairing",{drink:"champagne"})).result,/oysters/);
});
test("callback persists through lost response, wrapped retries, changing IDs",async()=>{
  timeout=true;
  assert.match((await call("request_callback",callback,a,503)).result,/unconfirmed/);
  for(let i=0;i<5;i++) assert.match((await call("request_callback",{parameters:{...callback,
    topic:" STOCK   question "},tool_call_id:String(i)})).result,/Already/);
  assert.equal(await count("intake"),1);
});
test("failed event intake makes no promise and retry saves once",async()=>{
  const p={phone,event_type:"Wedding",guest_count:24,budget:300};
  down=true;
  try{assert.match((await call("book_event_consultation",p,a,503)).result,/unconfirmed/);}
  finally{down=false;}
  assert.equal(await count("intake"),1);
  assert.match((await call("book_event_consultation",p)).result,/Saved/);
  assert.match((await call("book_event_consultation",p)).result,/Already/);
  assert.equal(await count("intake"),2);
});
test("strict verbal check and refusals block orders",async()=>{
  assert.match((await call("verify_age",{phone,attested_over_21:"false"})).result,/invalid/);
  assert.match((await call("place_order",cart)).result,/Age check/);
  const id=(await sql("insert into riley_stage.sessions(phone) values($1) returning token",["+1"+phone]))[0].token;
  for(const p of [{...yes,attested_birth_year:new Date().getUTCFullYear()-15},yes])
    assert.match((await call("verify_age",p,id)).result,/blocked/);
  assert.equal(await count("orders"),0);
});
test("catalog pricing, cart retries, session ownership, slot capacity and payment replay",async()=>{
  for(const token of [a,b]) assert.match((await call("verify_age",yes,token)).result,/Verbal/);
  for(const items of [[{item_id:"a",quantity:-1}],...["b","c","d","missing"].map(item_id=>[{item_id,quantity:1}]),
      [{item_id:"a",quantity:11}], [...cart.items,...cart.items]]) {
    assert.equal((await call("place_order",{...cart,items})).order_id,undefined);
  }
  assert.equal((await call("place_order",{...cart,confirmed:"true"})).order_id,undefined);
  assert.equal(await count("orders"),0);
  timeout=true;
  await call("place_order",cart,a,503);
  const retries=await Promise.all(Array.from({length:10},(_,i)=>call("place_order",{...cart,tool_call_id:String(i)})));
  assert.equal(await count("orders"),1);
  assert.equal(new Set(retries.map(x=>x.order_id)).size,1);
  assert.equal(retries[0].total_cents,4790);
  const owner={phone,order_id:retries[0].order_id};
  assert.match((await call("place_order",{...cart,items:[{item_id:"a",quantity:1}]})).result,/changed/);
  assert.equal((await call("check_order_status",owner)).total_cents,4790);
  assert.equal((await call("check_order_status",owner,b)).order_id,undefined);
  assert.equal((await call("check_order_status",{...owner,phone:"4075550143"})).order_id,undefined);
  for(const requested_time_iso of ["2020-01-01T10:00Z","2099-01-01T15:00:00","2099-01-04T18:00:00Z"])
    assert.equal((await call("schedule_pickup",{...owner,requested_time_iso})).pickup,undefined);
  for(let i=0;i<2;i++)
    assert.equal(Date.parse((await call("schedule_pickup",{...owner,requested_time_iso:slot})).pickup),Date.parse(slot));
  const other=await call("place_order",cart,b);
  assert.match((await call("schedule_pickup",{phone,order_id:other.order_id,requested_time_iso:slot},b)).result,/unavailable/);
  await call("send_payment_link",{...owner,sms_consent:"true"});
  await call("send_payment_link",{...owner,sms_consent:true},b);
  assert.equal(await count("payment_previews"),0);
  for(let i=0;i<5;i++)
    assert.match((await call("send_payment_link",{...owner,sms_consent:true})).result,/Preview only/);
  assert.equal(await count("payment_previews"),1);
});
test("expired test sessions and unknown IDs have no write access",async()=>{
  const id=(await sql("insert into riley_stage.sessions(phone,expires) values($1,now()-interval '1 minute') returning token",["+1"+phone]))[0].token;
  const before=await count("intake");
  for(const token of [id,crypto.randomUUID()]) {
    const reply=await call("request_callback",callback,token);
    assert.match(reply.result,/unconfirmed/);
  }
  assert.equal(await count("intake"),before);
});
test("anonymous role cannot read private data or execute the staging function",async()=>{
  for (const stmt of ["select * from riley_stage.sessions","select public.riley_stage_action(null,null,null)"])
    await assert.rejects(db.transaction(async tx=>{await tx.exec("set local role anon");await tx.exec(stmt);}),/permission denied/);
});
