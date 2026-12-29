// Separate entry point. No production bindings, setup imports, end-of-call or forwarding.
import { Hono } from "hono";
import baseline from "../worker/index";
import type { Env } from "../worker/lib/types";
import { additions, validId } from "./tools";

interface Stage {
  STAGE_ENABLED: string;
  STAGE_SECRET: string;
  STAGE_ORIGIN: string;
  STAGE_KEY: string;
  STAGE_RPC_TOKEN: string;
  STAGE_TOOLS: string;
}

export const original = ["check_inventory","lookup_customer","smart_recommend","log_caller",
  "update_preferences","add_to_waitlist"];
export const routes = [...original,...Object.keys(additions)];
const app = new Hono<{Bindings:Stage}>();
const object = (x: unknown): x is Record<string,unknown> =>
  !!x && typeof x === "object" && !Array.isArray(x);

app.post("/tools/:name", async c => {
  const cfg = c.env;
  // Restricted to a local PostgREST instance or the in-process test adapter.
  if (cfg?.STAGE_ENABLED !== "1" || !cfg.STAGE_KEY || !cfg.STAGE_SECRET ||
      !/^(https:\/\/db\.invalid|http:\/\/127\.0\.0\.1:\d{1,5})$/.test(cfg.STAGE_ORIGIN))
    return c.json({error:"Disabled"},503);
  if (c.req.header("x-webhook-secret") !== cfg.STAGE_SECRET) return c.json({error:"Unauthorized"},401);
  const name = c.req.param("name");
  if (!routes.includes(name) || !cfg.STAGE_TOOLS?.split(",").includes(name))
    return c.json({error:"Disabled tool"},404);
  const body: unknown = await c.req.json().catch(()=>null);
  if (!object(body) || ("tool_name" in body && name !== body.tool_name) ||
      ("parameters" in body && !object(body.parameters))) return c.json({error:"Invalid request"},400);
  const env: Env = {
    SUPABASE_URL:cfg.STAGE_ORIGIN, SUPABASE_ANON_KEY:cfg.STAGE_KEY, WEBHOOK_SECRET:cfg.STAGE_SECRET,
    N8N_WEBHOOK_URL:"", ELEVENLABS_API_KEY:"", WAITLIST_REPLAY_GUARD:"1", WAITLIST_PENDING_GUARD:"1"
  };
  if (original.includes(name)) {
    // The baseline dispatcher strips envelope metadata. Preserve the call ID for logging.
    if (name === "log_caller") {
      if (typeof body.conversation_id !== "string" || !body.conversation_id.trim()) {
        return c.json({error:"Conversation ID required"},400);
      }
      body.parameters = { ...(object(body.parameters) ? body.parameters : body),
        conversation_id:body.conversation_id.trim() };
    }
    const response = await baseline.request("/tools/"+name,{method:"POST",body:JSON.stringify(body),
      headers:{"x-webhook-secret":cfg.STAGE_SECRET,"Content-Type":"application/json"}},env);
    const data = await response.json() as {result:string};
    if (name === "log_caller" && data.result !== "Call logged successfully.") {
      return c.json({result:"Call log unconfirmed. Reconcile the conversation ID."},503);
    }
    return c.json({result:"Rehearsal only. "+data.result});
  }
  const token = c.req.header("x-stage-session");
  if (name !== "find_pairing" && (!validId(token) || !cfg.STAGE_RPC_TOKEN))
    return c.json({error:"Test session required"},403);
  try {
    const output = await additions[name](object(body.parameters) ? body.parameters : body,
      async (action,data) => {
        if (action !== name) throw Error("Unexpected action");
        const res = await fetch(cfg.STAGE_ORIGIN+"/rest/v1/rpc/riley_stage_action",{
          method:"POST", redirect:"error", signal:AbortSignal.timeout(4500),
          headers:{apikey:cfg.STAGE_KEY,Authorization:"Bearer "+cfg.STAGE_RPC_TOKEN,"Content-Type":"application/json"},
          body:JSON.stringify({p_session:token,p_action:name,p_data:data})
        });
        if (!res.ok) throw Error("Stage unavailable");
        const row: unknown = await res.json();
        if (!object(row)) throw Error("Invalid response");
        return row;
      },env);
    return c.json({...output,result:"Rehearsal only. "+output.result});
  } catch {
    console.warn("Rehearsal failed",name);
    return c.json({result:"Outcome unconfirmed. Check with staff before retrying."},503);
  }
});
export default app;
