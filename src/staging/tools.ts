import { toE164 } from "../worker/lib/phone";
import { findPairing } from "./find-pairing";
import type { Env } from "../worker/lib/types";

type Params = Record<string,unknown>;
type Run = (name: string, body: Params) => Promise<Params>;
type Handler = (p: Params, run: Run, env: Env) => Promise<Params>;
const invalid = { result: "Details missing or invalid. No action taken." };
const uncertain = { result: "Outcome unconfirmed. Ask staff to reconcile before retrying." };
const uuid = /^[a-f0-9]{8}-(?:[a-f0-9]{4}-){3}[a-f0-9]{12}$/;
export function validId(v: unknown): v is string { return typeof v === "string" && uuid.test(v); }

function text(value: unknown) {
  return typeof value === "string" && value.trim().length <= 200
    ? value.normalize("NFC").trim().replace(/\s+/g," ") : "";
}
function contact(value: unknown) {
  const phone = typeof value === "string" && /^[+\d ().-]+$/.test(value) && toE164(value);
  return phone && /^\+1[2-9]\d{2}55501\d{2}$/.test(phone) ? phone : null;
}
function intake(kind: string, required: string, optional: string[]): Handler {
  return async (p,run) => {
    const phone = contact(p.phone);
    if (!phone || !text(p[required])) return invalid;
    const data: Params = { phone, [required]:text(p[required]).toLowerCase() };
    for (const key of ["caller_name", ...optional]) {
      if (p[key] === undefined) continue;
      if (!text(p[key])) return invalid;
      data[key] = text(p[key]);
    }
    if (data.urgency && !["urgent","today","this_week","no_rush"].includes(String(data.urgency))) return invalid;
    if (kind === "book_event_consultation") {
      if (p.guest_count !== undefined) {
        if (typeof p.guest_count !== "number" || !Number.isSafeInteger(p.guest_count) || p.guest_count < 1) return invalid;
        data.guest_count = p.guest_count;
      }
      if (p.budget !== undefined) {
        if (typeof p.budget !== "number" || !Number.isFinite(p.budget) || p.budget < 0) return invalid;
        data.budget = p.budget;
      }
    }
    const {state} = await run(kind,data);
    if (state === "replay") return { result:"Already recorded in the test queue." };
    return state === "saved" ? { result:"Saved to the test queue. No booking or alert sent." } : uncertain;
  };
}

const verifyAge: Handler = async (p,run) => {
  const phone = contact(p.phone);
  if (!phone || typeof p.attested_over_21 !== "boolean") return invalid;
  const year = p.attested_birth_year;
  const eligible = year === undefined || (typeof year === "number" && Number.isInteger(year)
    && year >= 1900 && year < new Date().getUTCFullYear()-21);
  const {state} = await run("verify_age",{phone,attested_over_21:p.attested_over_21 && eligible});
  if (state === "blocked") return { result:"Age check blocked. Stop the order." };
  return state === "attested" ? {result:"Verbal statement recorded. Physical ID still required."} : uncertain;
};

function draft(row: Params) {
  if (row.state === "blocked") return { result:"Age check required. Stop the order." };
  if (row.state === "changed") return { result:"Cart changed. Review the existing draft with staff." };
  if (row.state === "unavailable") return { result:"Item or slot unavailable. No change made." };
  if (row.state !== "draft" || !validId(row.order_id) || typeof row.total_cents !== "number" ||
      !Number.isSafeInteger(row.total_cents) || row.total_cents <= 0) return uncertain;
  const pickup = row.pickup ? new Date(String(row.pickup)).toLocaleString("en-US",{timeZone:"America/New_York"})+" ET" : "unscheduled";
  return { result:"Test draft " + row.order_id + " $" + (row.total_cents/100).toFixed(2) + ", " + pickup +
    ". No purchase or stock hold.", order_id:row.order_id, total_cents:row.total_cents, pickup:row.pickup };
}
const placeOrder: Handler = async (p,run) => {
  const phone = contact(p.phone);
  if (!phone || p.confirmed !== true || p.fulfillment !== "pickup" || !Array.isArray(p.items)
      || !p.items.length || p.items.length > 20) return invalid;
  const cart = new Map<string,number>();
  for (const line of p.items) {
    const id = text(line?.item_id);
    if (!id || !Number.isSafeInteger(line.quantity) || line.quantity < 1 || line.quantity > 99 || cart.has(id)) return invalid;
    cart.set(id,line.quantity);
  }
  const items = [...cart.keys()].sort().map(item_id => ({item_id,quantity:cart.get(item_id)}));
  return draft(await run("place_order",{phone,items,fulfillment:"pickup",confirmed:true}));
};

function orderAction(action: string): Handler {
  return async (p,run) => {
    const phone = contact(p.phone);
    if (!phone || !validId(p.order_id)) return invalid;
    const data: Params = {phone,order_id:p.order_id};
    if (action === "send_payment_link") {
      if (p.sms_consent !== true) return invalid;
      const row = await run(action,{...data,sms_consent:true});
      return row.state === "preview" ? {result:"Preview only. No link, text or charge created."} : uncertain;
    }
    if (action === "schedule_pickup") {
      const raw = text(p.requested_time_iso);
      if (!/^\d{4}-\d\d-\d\dT\d\d:\d\d(:\d\d)?(Z|[+-]\d\d:\d\d)$/.test(raw)
          || !Number.isFinite(Date.parse(raw)) || Date.parse(raw) <= Date.now()
          || !Number.isFinite(Date.parse(raw.slice(0,10)+"T00:00:00Z"))
          || new Date(raw.slice(0,10)+"T00:00:00Z").toISOString().slice(0,10) !== raw.slice(0,10)) return invalid;
      data.requested_time_iso = new Date(raw).toISOString();
    }
    return draft(await run(action,data));
  };
}
export const additions: Record<string,Handler> = {
  find_pairing:(p,_run,env) => findPairing(p,env),
  request_callback:intake("request_callback","topic",["urgency","preferred_window"]),
  book_event_consultation:intake("book_event_consultation","event_type",["event_date","preferences","venue_or_address","notes"]),
  verify_age:verifyAge,
  place_order:placeOrder,
  check_order_status:orderAction("check_order_status"),
  schedule_pickup:orderAction("schedule_pickup"),
  send_payment_link:orderAction("send_payment_link"),
};
