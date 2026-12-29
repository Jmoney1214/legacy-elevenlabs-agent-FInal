// Independent PostgreSQL connections, real PostgREST, disposable local roles.
// Ignore all inherited database URLs and provider settings. Never connect to a linked project.
import assert from "node:assert/strict";
import { execFileSync, spawn } from "node:child_process";
import { randomBytes, createHmac } from "node:crypto";
import { once } from "node:events";
import { readFile, mkdtemp, rm, writeFile } from "node:fs/promises";
import { createServer } from "node:http";
import { setTimeout as delay } from "node:timers/promises";
import { Client } from "pg";
import app,{routes} from "../src/staging/index.ts";

const root=await mkdtemp("/tmp/riley-");
const data=root+"/pg";
const clean={PATH:process.env.PATH,LD_LIBRARY_PATH:process.env.LD_LIBRARY_PATH,LANG:"C"};
const local=(bin,...args)=>execFileSync(bin,args,{env:clean,stdio:["ignore","pipe","inherit"]});
const listen=async server=>{
  server.listen(0,"127.0.0.1");
  await once(server,"listening");
  return server.address().port;
};
const role="riley_rehearsal";
const secret=randomBytes(32).toString("hex");
const encode=obj=>Buffer.from(JSON.stringify(obj)).toString("base64url");
const claims=encode({alg:"HS256",typ:"JWT"})+"."+encode({role,exp:Math.floor(Date.now()/1000)+180});
const key=claims+"."+createHmac("sha256",secret).update(claims).digest("base64url");
const password=randomBytes(32).toString("hex");
const restPassword=randomBytes(32).toString("hex");
const pgProbe=createServer();
const pgPort=await listen(pgProbe);
await new Promise(resolve=>pgProbe.close(resolve));
const db=new Client({host:"127.0.0.1",user:"postgres",password,database:"postgres",port:pgPort,ssl:false});
const query=async (sql,args=[])=>(await db.query(sql,args)).rows;
const count=async table=>(await query("select count(*)::int n from "+table))[0].n;
let started=false,api,proxy;
try {
  await writeFile(root+"/pw",password+"\n",{mode:0o600});
  local("initdb","-D",data,"-U","postgres","-E","UTF8","--locale=C","--auth=scram-sha-256","--pwfile="+root+"/pw");
  try {local("pg_ctl","-D",data,"-l",root+"/pg.log","-o","-c listen_addresses=127.0.0.1 -c unix_socket_directories='' -p "+pgPort,"-w","start");} catch(e){console.error(await readFile(root+"/pg.log","utf8")); throw e;}
  started=true;
  await db.connect();
  await db.query("create role anon; create role authenticated; create role service_role; create role authenticator login noinherit password '"+restPassword+"'; grant anon to authenticator");
  const localProject=local(process.execPath,"staging/prepare.mjs").toString().trim();
  try {
    const sql=await readFile(localProject+"/supabase/migrations/20261229000100_synthetic.sql","utf8");
    await db.query("ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT EXECUTE ON FUNCTIONS TO anon, authenticated, service_role");
    await db.query(sql);
    await assert.rejects(db.query(sql),/Expected an empty rehearsal database/);
  } finally {
    if (/^\/tmp\/riley-local-[a-zA-Z0-9]+$/.test(localProject)) await rm(localProject,{recursive:true,force:true});
  }
  const phone="+14075550142";
  const [a,b]=(await query("insert into riley_stage.sessions(phone) values($1),($1) returning token",[phone])).map(r=>r.token);
  const slot="2099-01-03T18:00:00Z";
  await query("insert into riley_stage.slots values ($1)",[slot]);
  const probe=createServer();
  const port=await listen(probe);
  await new Promise(resolve=>probe.close(resolve));
  api=spawn("postgrest",[],{env:{...clean,PGRST_DB_URI:"postgresql://authenticator:"+restPassword+"@127.0.0.1:"+pgPort+"/postgres",
    PGRST_SERVER_HOST:"127.0.0.1",PGRST_SERVER_PORT:String(port),PGRST_DB_ANON_ROLE:"anon",
    PGRST_DB_SCHEMAS:"public",PGRST_DB_POOL:"10",PGRST_JWT_SECRET:secret,PGRST_LOG_LEVEL:"crit"},
    stdio:["ignore","ignore","inherit"]});
  let error;
  api.on("error",e=>{error=e;});
  const rest="http://127.0.0.1:"+port;
  for(let i=0;i<100;i++){
    if(error) throw error;
    if(api.exitCode!==null) throw Error("PostgREST exited");
    if((await fetch(rest+"/inventory",{headers:{Authorization:"Bearer "+key}}).catch(()=>null))?.ok)break;
    await delay(100);
  }
  assert.equal((await fetch(rest+"/inventory",{headers:{Authorization:"Bearer "+key}})).status,200);
  assert.ok([401,403,404].includes((await fetch(rest+"/inventory")).status));
  assert.ok([401,403,404].includes((await fetch(rest+"/restock_interest",{headers:{Authorization:"Bearer "+key}})).status));
  // Strip only the Supabase gateway prefix. All SQL, role checks and HTTP responses are real.
  proxy=createServer(async(req,res)=>{
    if(!req.url.startsWith("/rest/v1/") || req.headers.apikey!==key){res.writeHead(403).end();return;}
    const chunks=[];
    for await(const chunk of req)chunks.push(chunk);
    const headers=new Headers();
    for(const name of ["content-type","authorization","prefer"]) if(req.headers[name])headers.set(name,req.headers[name]);
    try{
      const target=await fetch(rest+req.url.slice(8),{method:req.method,headers,
        redirect:"error",body:chunks.length?Buffer.concat(chunks):undefined});
      res.writeHead(target.status,{"Content-Type":target.headers.get("content-type")||"application/json"});
      res.end(Buffer.from(await target.arrayBuffer()));
    }catch{res.writeHead(502).end();}
  });
  const env={STAGE_ENABLED:"1",STAGE_KEY:key,STAGE_RPC_TOKEN:key,STAGE_SECRET:randomBytes(32).toString("hex"),
    STAGE_TOOLS:routes.join(","),STAGE_ORIGIN:"http://127.0.0.1:"+await listen(proxy)};
  const seen=new Set();
  async function run(name,body,token=a,status=200){
    const result=await app.request("/tools/"+name,{method:"POST",headers:{
      "content-type":"application/json","x-webhook-secret":env.STAGE_SECRET,"x-stage-session":token
    },body:JSON.stringify(body)},env);
    const obj=await result.json();
    assert.equal(result.status,status,name+" "+obj.result);
    seen.add(name);
    return obj;
  }
  const batch=(n,fn)=>Promise.all(Array.from({length:n},(_,i)=>fn(i)));
  assert.match((await run("check_inventory",{product_name:"Cabernet"})).result,/23.95.*In stock/);
  const log={phone,caller_name:"Synthetic Example",conversation_id:"test-call",summary:"Test"};
  assert.match((await run("log_caller",log)).result,/logged successfully/);
  assert.equal(await count("customer_interactions"),1);
  assert.equal((await query("select conversation_id from customer_interactions"))[0].conversation_id,"test-call");
  await run("log_caller",{phone},a,400);
  assert.match((await run("update_preferences",{customer_id:1,preferences:{notes:"Test preference"}})).result,/Updated 1/);
  assert.match((await run("lookup_customer",{phone})).result,/Synthetic Example.*Test preference/s);
  assert.match((await run("smart_recommend",{customer_id:1,budget:19})).result,/Sample Riesling/);
  assert.match((await run("find_pairing",{food:"steak",budget:25})).result,/Test Cabernet/);
  const list=await batch(20,i=>run("add_to_waitlist",i%2?
    {parameters:{phone,product_name:"Test Bottle"},tool_call_id:"different-"+i}:
    {phone:"407-555-0142",product_name:" Test   BOTTLE "}));
  assert.equal(list.filter(x=>x.result.includes("already received")).length,19);
  assert.equal(await count("restock_interest"),1);
  const pool=(await query("select count(*)::int n from pg_stat_activity where usename='authenticator' and backend_type='client backend' and query not ilike 'listen %'"))[0].n;
  assert.ok(pool>1);
  console.log("PostgREST connections",pool,"• 20 submissions, 1 pending request");
  for(const [name,p] of [["request_callback",{topic:"Status"}],["book_event_consultation",{event_type:"Wedding"}]]){
    const replies=await batch(8,()=>run(name,{phone,...p}));
    assert.equal(replies.filter(r=>/Saved/.test(r.result)).length,1);
    assert.equal(replies.filter(r=>/Already/.test(r.result)).length,7);
  }
  assert.equal(await count("riley_stage.intake"),2);
  const cart={phone,items:[{item_id:"test-a",quantity:2}],confirmed:true,fulfillment:"pickup"};
  assert.match((await run("place_order",cart)).result,/Age check/);
  for(const token of [a,b])assert.match((await run("verify_age",{phone,attested_over_21:true},token)).result,/Verbal/);
  const drafts=await batch(10,()=>run("place_order",cart));
  assert.equal(new Set(drafts.map(d=>d.order_id)).size,1);
  assert.equal(await count("riley_stage.orders"),1);
  const order={phone,order_id:drafts[0].order_id};
  assert.equal((await run("check_order_status",order)).total_cents,4790);
  assert.equal((await run("check_order_status",order,b)).order_id,undefined);
  const second=(await run("place_order",cart,b)).order_id;
  const pickups=await Promise.all([run("schedule_pickup",{...order,requested_time_iso:slot}),
    run("schedule_pickup",{phone,order_id:second,requested_time_iso:slot},b)]);
  assert.equal(pickups.filter(p=>p.pickup).length,1);
  assert.equal(pickups.filter(p=>/unavailable/.test(p.result)).length,1);
  const payments=await batch(8,()=>run("send_payment_link",{...order,sms_consent:true}));
  assert.ok(payments.every(p=>/Preview only/.test(p.result)));
  assert.equal(await count("riley_stage.payment_previews"),1);
  assert.equal(seen.size,14);
  console.log("PASS • 14 tools, callback and event deduplication, one draft per session, slot race and payment previews");
}finally{
  proxy?.close();
  if(api?.pid && api.exitCode===null && !api.signalCode){
    const done=once(api,"exit"); api.kill(); await done;
  }
  await db.end();
  if(started)local("pg_ctl","-D",data,"-m","fast","-w","stop");
  await rm(root,{recursive:true,force:true});
}
