import type { RestockInterest } from "./types";

export interface EventContext { tool_call_id?: unknown; conversation_id?: unknown }

function identifier(value: unknown): string {
  return typeof value === "string" ? value.trim() : "";
}

function normalize(value: string | null): string {
  return (value ?? "").normalize("NFC").trim().replace(/\s+/g, " ").toLowerCase();
}

// Single-store table. Before sharing a store backend, include a trusted tenant ID.
// Product and notes distinguish sizes, quantities and corrected requests.
export async function waitlistKey(entry: RestockInterest, context: EventContext): Promise<string> {
  const call = identifier(context.tool_call_id);
  const conversation = identifier(context.conversation_id);
  const scope = call || conversation ? "event" : "open";
  const bytes = new TextEncoder().encode(JSON.stringify([
    "add_to_waitlist.v1", conversation, call, entry.customer_phone,
    normalize(entry.product_requested), normalize(entry.notes),
  ]));
  const digest = new Uint8Array(await crypto.subtle.digest("SHA-256", bytes));
  return scope + ":" + Array.from(digest, b => b.toString(16).padStart(2, "0")).join("");
}
