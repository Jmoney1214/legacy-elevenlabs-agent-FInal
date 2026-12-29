-- ═══════════════════════════════════════════════════════════════════
-- Migration 005: Notes on waitlist requests
-- Riley collects details like quantity or size alongside the product.
-- ═══════════════════════════════════════════════════════════════════

ALTER TABLE restock_interest
    ADD COLUMN IF NOT EXISTS notes TEXT;
