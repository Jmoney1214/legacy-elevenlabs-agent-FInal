-- Run once, first on an isolated copy with 005-restock-interest-notes applied.
-- Existing writers omit this column. No backfill, deletes, new read grants or RLS changes.
BEGIN;
SET LOCAL lock_timeout = '2s';
SET LOCAL statement_timeout = '15s';
ALTER TABLE public.restock_interest ADD COLUMN riley_request_key text
  CHECK (riley_request_key IS NULL OR riley_request_key ~ '^(event|open):[0-9a-f]{64}$');

-- Replaying a specific event still must not re-enroll a notified customer.
CREATE UNIQUE INDEX riley_waitlist_event_uq ON public.restock_interest (riley_request_key)
  WHERE riley_request_key LIKE 'event:%';
-- Without an event ID, keep one identical pending request, allow a new one after notification.
CREATE UNIQUE INDEX riley_waitlist_open_uq ON public.restock_interest (riley_request_key)
  WHERE riley_request_key LIKE 'open:%' AND notified IS NOT TRUE;
NOTIFY pgrst, 'reload schema';
COMMIT;
