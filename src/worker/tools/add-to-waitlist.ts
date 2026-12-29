import { insertOnly } from "../lib/supabase";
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
  env: Env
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
    await insertOnly(env, "restock_interest", { ...entry });
    return {
      result: `You've been added to our waitlist for ${productName}. We'll reach out as soon as it's back in stock!`,
    };
  } catch (error) {
    const msg = error instanceof Error ? error.message : String(error);
    console.error("add_to_waitlist error:", msg);
    // Never tell the caller they're on the list when the save failed.
    return {
      result: `The waitlist request for ${productName} was NOT saved. Do not say they were added. Apologize briefly and offer to transfer them to the team.`,
    };
  }
}
