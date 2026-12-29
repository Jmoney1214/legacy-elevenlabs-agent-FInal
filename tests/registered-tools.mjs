// Local compatibility check. All provider requests terminate inside this process.
import { test } from "node:test";
import assert from "node:assert/strict";
import app from "../src/worker/index.ts";
const sample = { phone:"4075550142", product_name:"Mock" };
const items = [{description:"Mock",price:25,qoh:2,in_stock:true,item_id:"1"}];
const cases = [
  ["check_inventory",sample, /In stock/,["search_inventory"]],
  ["lookup_customer",sample, /New caller/,["get_customer_context"]],
  ["add_to_waitlist",sample, /been added/,["restock_interest"]],
  ["log_caller",sample, /logged successfully/,["customers","customer_interactions"]],
  ["smart_recommend",{budget:30},/Mock/,["inventory"]],
  ["update_preferences",{customer_id:1,preferences:{notes:"test"}},/Updated 1/,["customer_preferences"]],
];
for(const [name,params,expected,paths] of cases) {
  test(name+" • legacy dispatch and provider calls", async t=>{
    const seen=[];
    t.mock.method(globalThis,"fetch",async (url,init)=>{
      const path=new URL(url).pathname.split("/").pop();
      seen.push(path);
      if(path==="get_customer_context")return Response.json({customer:null});
      if(path==="restock_interest"){
        assert.equal("riley_request_key" in JSON.parse(init.body),false);
        return new Response(null,{status:201});
      }
      return Response.json(path==="inventory"||path==="search_inventory"?items:[{id:1}]);
    });
    const env={SUPABASE_URL:"https://db.invalid",SUPABASE_ANON_KEY:"fake",WEBHOOK_SECRET:"unit"};
    for (const body of [params,{parameters:params,tool_call_id:"mock",conversation_id:"mock"}]){
      seen.length=0;
      const res=await app.request("/tools/"+name,{method:"POST",headers:{"x-webhook-secret":"unit","Content-Type":"application/json"},body:JSON.stringify(body)},env);
      assert.equal(res.status,200);
      assert.match((await res.json()).result,expected);
      assert.deepEqual(seen,paths);
    }
  });
}
