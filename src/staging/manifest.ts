// Local review contract. Never uploads settings or loads the live agent prompt.
import { routes } from "./index";

const string = {type:"string"};
const number = {type:"number"};
const boolean = {type:"boolean"};
const phone = {type:"string",description:"Synthetic phone bound to the test session"};
const order = {phone,order_id:string};
function schema(properties: Record<string,unknown>, required: string[]) {
  return {type:"object", properties, required, additionalProperties:false};
}
const extensions = {
  find_pairing:schema({food:string,drink:string,budget:number},[]),
  request_callback:schema({phone,caller_name:string,topic:string,preferred_window:string,
    urgency:{type:"string",enum:["urgent","today","this_week","no_rush"]}},["phone","topic"]),
  book_event_consultation:schema({phone,caller_name:string,event_type:string,event_date:string,
    guest_count:number,budget:number,preferences:string,venue_or_address:string,notes:string},["phone","event_type"]),
  verify_age:schema({phone,attested_over_21:boolean,attested_birth_year:number},["phone","attested_over_21"]),
  place_order:schema({phone,confirmed:boolean,fulfillment:{type:"string",enum:["pickup"]},
    items:{type:"array",items:schema({item_id:string,quantity:{type:"integer",minimum:1,maximum:99}},
      ["item_id","quantity"])}},["phone","confirmed","fulfillment","items"]),
  check_order_status:schema(order,["phone","order_id"]),
  schedule_pickup:schema({...order,requested_time_iso:string},["phone","order_id","requested_time_iso"]),
  send_payment_link:schema({...order,sms_consent:boolean},["phone","order_id","sms_consent"])
};
export function rehearsalManifest(base: {name:string;webhook:{api_schema:unknown}}[]) {
  const tools = [...base.map(t=>({name:t.name,schema:t.webhook.api_schema})),
    ...Object.entries(extensions).map(([name,schema])=>({name,schema}))];
  if (tools.length!==14 || routes.length!==14 || new Set(tools.map(t=>t.name)).size!==14 ||
      tools.some(t=>!routes.includes(t.name))) throw Error("Tool list mismatch");
  return {
    instructions:"Synthetic rehearsal only. Never promise an action. Use verified catalog IDs. Ask for explicit age attestation, pickup cart confirmation and separate SMS permission. Stop on uncertainty. Payment preview sends nothing.",
    tools:tools.map(t=>({...t,path:"/tools/"+t.name,method:"POST"}))
  };
}
