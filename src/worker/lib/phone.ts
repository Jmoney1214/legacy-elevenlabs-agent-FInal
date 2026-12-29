/**
 * Normalize a US phone number to E.164 (+1XXXXXXXXXX).
 * Returns null when the input isn't a full number — Riley sometimes passes
 * placeholders like "unknown" when the caller hasn't given one.
 */
export function toE164(phone: string): string | null {
  const digits = phone.replace(/\D/g, "");
  if (digits.length === 10) return `+1${digits}`;
  if (digits.length === 11 && digits.startsWith("1")) return `+${digits}`;
  if (phone.trim().startsWith("+") && digits.length >= 8 && digits.length <= 15) return `+${digits}`;
  return null;
}
