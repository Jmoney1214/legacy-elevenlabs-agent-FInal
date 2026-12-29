import { waitlistKey, type EventContext } from "../lib/waitlist-key";
import { insertOnly, InsertOnlyError } from "../lib/supabase";
import { toE164 } from "../lib/phone";
import type { Env, RestockInterest, ToolResponse } from "../lib/types";

/**
 * add_to_waitlist — Add a caller to the restock waitlist.
 *
 * Parameters:
 *   phone: string
 *   product_name: string — the product they want notified about
 *   caller_name?: string
 *   notes?: string
 */
export async function addToWaitlist(
  params: Record<string, unknown>,
  env: Env,
  context: EventContext = {}
): Promise<ToolResponse> {
  const productName = String(params.product_name ?? "").trim();
  if (!productName) {
    return { result: "I need to know which product you'd like to be notified about." };
  }

  const phone = toE164(String(params.phone ?? ""));
  if (!phone) {
    return {
      result: `Not added yet: a full 10-digit phone number is needed. Ask the caller for the best number to reach them about ${productName}, then try again.`,
    };
  }

  const entry: RestockInterest = {
    customer_phone: phone,
    customer_name: params.caller_name ? String(params.caller_name).trim() : null,
    product_requested: productName,
    notes: params.notes ? String(params.notes).trim() : null,
  };

  try {
    const guard = env.WAITLIST_REPLAY_GUARD === "1";
    const row = guard ? {
      ...entry,
      ...(env.WAITLIST_PENDING_GUARD === "1"
        ? { riley_pending_key: await waitlistKey(entry, {}) }
        : {}),
      riley_request_key: await waitlistKey(entry, {
        tool_call_id: context.tool_call_id ?? params.tool_call_id,
        conversation_id: context.conversation_id ?? params.conversation_id,
      }),
    } : { ...entry };
    const outcome = await insertOnly(env, "restock_interest", row);
    if (outcome === "replay") {
      return { result: `We've already received this request for ${productName}. No second entry was created.` };
    }
    return {
      result: `You've been added to our waitlist for ${productName}. We'll reach out as soon as it's back in stock!`,
    };
  } catch (error) {
    // Never log a raw provider response. A timeout can happen after commit.
    const status = error instanceof InsertOnlyError ? error.status : undefined;
    console.error("add_to_waitlist save unconfirmed", status ?? "transport or unexpected response");
    if (!status || status === 408 || status >= 500) {
      return { result: "Save unconfirmed. Do not promise a notification. Offer to transfer the caller to the team." };
    }
    // Never tell the caller they're on the list when the save failed.
    return {
      result: `The waitlist request for ${productName} was NOT saved. Do not say they were added. Apologize briefly and offer to transfer them to the team.`,
    };
  }
}
