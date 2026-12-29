-- Optional second guard, after 006. Excludes historical and unguarded writes.
BEGIN;
SET LOCAL lock_timeout = '2s';
SET LOCAL statement_timeout = '15s';
ALTER TABLE public.restock_interest ADD COLUMN riley_pending_key text
  CHECK (riley_pending_key IS NULL OR riley_pending_key ~ '^open:[0-9a-f]{64}$');
CREATE UNIQUE INDEX riley_waitlist_pending_uq ON public.restock_interest (riley_pending_key)
  WHERE riley_pending_key IS NOT NULL AND notified IS NOT TRUE;
NOTIFY pgrst, 'reload schema';
COMMIT;
