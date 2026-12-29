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

async function callTool(body: Record<string, unknown>) {
  const res = await app.request(
    "/tools/add_to_waitlist",
    {
      method: "POST",
      headers: { "Content-Type": "application/json", "x-webhook-secret": "secret" },
      body: JSON.stringify(body),
    },
    env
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
