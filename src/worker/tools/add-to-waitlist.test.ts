import assert from "node:assert/strict";
import { afterEach, test } from "node:test";
import app from "../index";
import type { Env } from "../lib/types";

const env = {
  SUPABASE_URL: "https://db.test",
  SUPABASE_ANON_KEY: "anon",
  WEBHOOK_SECRET: "secret",
} as Env;

const realFetch = globalThis.fetch;
afterEach(() => {
  globalThis.fetch = realFetch;
});

/** Stub Supabase and record what the worker sends it. */
function stubSupabase(respond: () => Response) {
  const calls: Array<{ url: string; prefer: string | null; body: Record<string, unknown> }> = [];
  globalThis.fetch = (async (url: string, init: RequestInit) => {
    calls.push({
      url: String(url),
      prefer: new Headers(init.headers).get("Prefer"),
      body: JSON.parse(String(init.body)),
    });
    return respond();
  }) as typeof fetch;
  return calls;
}

async function callTool(body: Record<string, unknown>, settings: Env = env) {
  const res = await app.request(
    "/tools/add_to_waitlist",
    {
      method: "POST",
      headers: { "Content-Type": "application/json", "x-webhook-secret": "secret" },
      body: JSON.stringify(body),
    },
    settings
  );
  assert.equal(res.status, 200);
  return ((await res.json()) as { result: string }).result;
}

test("saves a request in the shape ElevenLabs sends it", async () => {
  const calls = stubSupabase(() => new Response(null, { status: 201 }));
  const result = await callTool({
    phone: "407-555-0142",
    product_name: "Rock Angel",
    caller_name: "Pat Example",
    notes: "Wants two bottles",
  });

  assert.equal(calls.length, 1);
  assert.equal(calls[0].url, "https://db.test/rest/v1/restock_interest");
  assert.equal(calls[0].prefer, "return=minimal");
  assert.deepEqual(calls[0].body, {
    customer_phone: "+14075550142",
    customer_name: "Pat Example",
    product_requested: "Rock Angel",
    notes: "Wants two bottles",
  });
  assert.match(result, /added to our waitlist for Rock Angel/);
});

test("does not claim success when the save fails", async () => {
  stubSupabase(() => new Response('{"message":"no such column"}', { status: 400 }));
  const result = await callTool({ phone: "4075550142", product_name: "Rock Angel" });
  assert.match(result, /NOT saved/);
  assert.doesNotMatch(result, /You've been added/);
});

test("asks for a number instead of saving a placeholder", async () => {
  const calls = stubSupabase(() => new Response(null, { status: 201 }));
  for (const phone of ["unknown", "", "555-0142"]) {
    assert.match(await callTool({ phone, product_name: "Rock Angel" }), /10-digit phone number/);
  }
  assert.equal(calls.length, 0);
});

const guarded = { ...env, WAITLIST_REPLAY_GUARD: "1" };
const request = { phone: "4075550142", product_name: "Mock Product", notes: "2 bottles" };
const created = () => new Response(null, { status: 201 });
function conflict(index: string, code = "23505") {
  return Response.json({ code, message: 'duplicate key value violates unique constraint "' + index + '"' }, { status: 409 });
}

test("guarded requests preserve write-only access and normalize flat/wrapped retries", async () => {
  const calls = stubSupabase(created);
  const meta = { conversation_id: "A", tool_call_id: "T" };
  await callTool({ ...request, ...meta }, guarded);
  await callTool({ ...meta, parameters: { ...request, phone: "+1 407-555-0142", product_name: " mock   PRODUCT " } }, guarded);
  await callTool({ parameters: { ...request, ...meta } }, guarded);
  const key = calls[0].body.riley_request_key;
  assert.match(String(key), /^event:[a-f0-9]{64}$/);
  for (const c of calls) {
    assert.equal(c.body.riley_request_key, key);
    assert.equal(c.prefer, "return=minimal");
    assert.ok(!("conversation_id" in c.body) && !("tool_call_id" in c.body));
  }
});

test("different request details or event IDs remain independent", async () => {
  const calls = stubSupabase(created);
  for (const change of [{}, { notes: "3 bottles" }, { product_name: "Other" },
    { phone: "4075550123" }, { tool_call_id: "2" }, { conversation_id: "B" }]) {
    await callTool({ ...request, conversation_id: "A", tool_call_id: "1", ...change }, guarded);
  }
  assert.equal(new Set(calls.map(c => c.body.riley_request_key)).size, 6);
});

test("identifier-free calls use an open request key and acknowledge its specific conflict", async () => {
  const calls = stubSupabase(() => conflict("riley_waitlist_open_uq"));
  const result = await callTool(request, guarded);
  assert.match(String(calls[0].body.riley_request_key), /^open:[a-f0-9]{64}$/);
  assert.match(result, /already received/);
  assert.doesNotMatch(result, /been added/);
});

test("an event replay is recognized even when the initial response was lost", async () => {
  let first = true;
  const calls = stubSupabase(() => {
    if (first) { first = false; throw new Error("simulated timeout"); }
    return conflict("riley_waitlist_event_uq");
  });
  const body = { ...request, tool_call_id: "retry" };
  assert.match(await callTool(body, guarded), /unconfirmed/);
  assert.match(await callTool(body, guarded), /already received/);
  assert.equal(calls[0].body.riley_request_key, calls[1].body.riley_request_key);
});

test("unrelated errors never claim enrollment or fall back to an unprotected insert", async () => {
  for (const response of [
    conflict("restock_interest_pkey"), conflict("riley_waitlist_event_uq"),
    conflict("riley_waitlist_open_uq", "23503"), new Response("gateway", {status:409}),
    new Response(null,{status:503}), new Response(null,{status:400}),
  ]) {
    const calls = stubSupabase(() => response);
    const result = await callTool(request, guarded);
    assert.doesNotMatch(result, /already received|been added/);
    assert.match(result, /NOT saved|unconfirmed/);
    assert.equal(calls.length, 1);
  }
});

test("flag off retains legacy payload even with tool metadata", async () => {
  const calls = stubSupabase(created);
  await callTool({ ...request, tool_call_id: "retry" }, { ...env, WAITLIST_REPLAY_GUARD: "0" });
  assert.ok(!("riley_request_key" in calls[0].body));
});
