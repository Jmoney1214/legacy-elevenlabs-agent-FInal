-- Disposable PostgreSQL only. Requires a dedicated riley_rehearsal role and
-- a synthetic public.inventory(item_id text UNIQUE, description, price, qoh,
-- in_stock, is_allocated, category). No grants to anon, no customer joins.
BEGIN;
CREATE SCHEMA riley_stage;
REVOKE ALL ON SCHEMA riley_stage FROM PUBLIC;
CREATE TABLE riley_stage.sessions (
  token uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  phone text NOT NULL CHECK(phone ~ '^\+1[2-9][0-9]{2}55501[0-9]{2}$'),
  expires timestamptz NOT NULL DEFAULT now()+interval '30 minutes',
  attested boolean, attested_at timestamptz
);
CREATE TABLE riley_stage.intake (
  session_id uuid REFERENCES riley_stage.sessions, kind text NOT NULL, details jsonb NOT NULL,
  received timestamptz DEFAULT now(), PRIMARY KEY(session_id, kind, details)
);
-- Only explicitly seeded, single-capacity rehearsal slots are bookable.
CREATE TABLE riley_stage.slots (starts timestamptz PRIMARY KEY);
CREATE TABLE riley_stage.orders (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  session_id uuid UNIQUE NOT NULL REFERENCES riley_stage.sessions,
  items jsonb NOT NULL, total_cents bigint NOT NULL CHECK(total_cents>0),
  pickup timestamptz UNIQUE REFERENCES riley_stage.slots, created timestamptz DEFAULT now()
);
CREATE TABLE riley_stage.payment_previews (
  order_id uuid PRIMARY KEY REFERENCES riley_stage.orders, created timestamptz DEFAULT now()
);
ALTER TABLE riley_stage.sessions ENABLE ROW LEVEL SECURITY;
ALTER TABLE riley_stage.intake ENABLE ROW LEVEL SECURITY;
ALTER TABLE riley_stage.slots ENABLE ROW LEVEL SECURITY;
ALTER TABLE riley_stage.orders ENABLE ROW LEVEL SECURITY;
ALTER TABLE riley_stage.payment_previews ENABLE ROW LEVEL SECURITY;
CREATE FUNCTION public.riley_stage_action(p_session uuid, p_action text, p_data jsonb)
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, riley_stage AS $$
DECLARE
  s sessions%ROWTYPE;
  o orders%ROWTYPE;
  line jsonb;
  product record;
  quantity integer;
  total bigint := 0;
  slot timestamptz;
  approved boolean;
BEGIN
  SELECT * INTO s FROM sessions WHERE token=p_session FOR UPDATE;
  IF NOT FOUND OR s.expires<=clock_timestamp() OR s.phone IS DISTINCT FROM p_data->>'phone'
    THEN RETURN '{"state":"denied"}'; END IF;
  IF p_action IN ('book_event_consultation','request_callback') THEN
    IF octet_length(p_data::text)>1800 OR
      nullif(trim(p_data->>(CASE WHEN p_action='request_callback' THEN 'topic' ELSE 'event_type' END)),'') IS NULL
      THEN RETURN '{"state":"invalid"}'; END IF;
    INSERT INTO intake(session_id,kind,details) VALUES (s.token,p_action,p_data-'phone')
      ON CONFLICT DO NOTHING;
    RETURN jsonb_build_object('state', CASE WHEN FOUND THEN 'saved' ELSE 'replay' END);
  ELSIF p_action='verify_age' THEN
    -- A refusal locks this rehearsal. A stale affirmative retry cannot undo it.
    approved := (p_data->'attested_over_21'='true'::jsonb) IS TRUE AND s.attested IS DISTINCT FROM false;
    UPDATE sessions SET attested=approved,attested_at=clock_timestamp()
      WHERE token=s.token AND attested IS DISTINCT FROM approved;
    RETURN jsonb_build_object('state', CASE WHEN approved THEN 'attested' ELSE 'blocked' END);
  END IF;
  IF s.attested IS DISTINCT FROM true THEN RETURN '{"state":"blocked"}'; END IF;
  SELECT * INTO o FROM orders WHERE session_id=s.token FOR UPDATE;
  IF p_action='place_order' THEN
    IF p_data->'confirmed' IS DISTINCT FROM 'true'::jsonb OR p_data->>'fulfillment' IS DISTINCT FROM 'pickup'
       OR jsonb_typeof(p_data->'items') IS DISTINCT FROM 'array'
       OR jsonb_array_length(p_data->'items') NOT BETWEEN 1 AND 20
       OR (SELECT count(DISTINCT value->>'item_id') FROM jsonb_array_elements(p_data->'items'))
          <> jsonb_array_length(p_data->'items') THEN RETURN '{"state":"invalid"}'; END IF;
    IF o.id IS NOT NULL THEN
      IF o.items IS DISTINCT FROM p_data->'items' THEN RETURN '{"state":"changed"}'; END IF;
    ELSE
      FOR line IN SELECT value FROM jsonb_array_elements(p_data->'items') ORDER BY value->>'item_id' LOOP
        quantity := (line->>'quantity')::integer;
        SELECT i.price, i.qoh INTO product FROM public.inventory i
          WHERE i.item_id=line->>'item_id' AND i.in_stock AND i.is_allocated IS FALSE
            AND i.price BETWEEN 0.01 AND 100000 AND i.qoh >= quantity FOR SHARE;
        IF NOT FOUND OR quantity IS NULL OR quantity NOT BETWEEN 1 AND 99
          THEN RETURN '{"state":"unavailable"}'; END IF;
        total := total + round(product.price::numeric*100)::bigint*quantity;
      END LOOP;
      INSERT INTO orders(session_id,items,total_cents)
        VALUES (s.token,p_data->'items',total) RETURNING * INTO o;
    END IF;
  ELSE
    IF o.id IS NULL OR o.id::text IS DISTINCT FROM p_data->>'order_id'
      THEN RETURN '{"state":"denied"}'; END IF;
    IF p_action='schedule_pickup' THEN
      slot := (p_data->>'requested_time_iso')::timestamptz;
      IF slot IS NULL OR slot<=clock_timestamp() OR (o.pickup IS NOT NULL AND o.pickup<>slot)
        THEN RETURN '{"state":"unavailable"}'; END IF;
      PERFORM 1 FROM slots WHERE starts=slot FOR UPDATE;
      IF NOT FOUND THEN RETURN '{"state":"unavailable"}'; END IF;
      BEGIN
        UPDATE orders SET pickup=slot WHERE id=o.id AND pickup IS NULL;
      EXCEPTION WHEN unique_violation THEN RETURN '{"state":"unavailable"}';
      END;
      o.pickup := slot;
    ELSIF p_action='send_payment_link' THEN
      IF p_data->'sms_consent' IS DISTINCT FROM 'true'::jsonb THEN RETURN '{"state":"denied"}'; END IF;
      INSERT INTO payment_previews(order_id) VALUES (o.id) ON CONFLICT DO NOTHING;
      RETURN '{"state":"preview"}';
    ELSIF p_action IS DISTINCT FROM 'check_order_status' THEN RETURN '{"state":"invalid"}';
    END IF;
  END IF;
  RETURN jsonb_build_object('state','draft','order_id',o.id,'total_cents',o.total_cents,'pickup',o.pickup);
END;
$$;
REVOKE ALL ON FUNCTION public.riley_stage_action(uuid,text,jsonb) FROM PUBLIC;
-- Remove grants inherited from platform default privileges before verifying access.
DO $$
DECLARE role_name text;
BEGIN
  FOR role_name IN SELECT rolname FROM pg_roles WHERE rolname IN ('anon','authenticated','service_role') LOOP
    EXECUTE format('REVOKE ALL ON FUNCTION public.riley_stage_action(uuid,text,jsonb) FROM %I',role_name);
    IF has_function_privilege(role_name, 'public.riley_stage_action(uuid,text,jsonb)', 'EXECUTE') THEN
      RAISE EXCEPTION 'Unexpected default grant to %', role_name;
    END IF;
  END LOOP;
END;
$$;
GRANT EXECUTE ON FUNCTION public.riley_stage_action(uuid,text,jsonb) TO riley_rehearsal;
COMMIT;
