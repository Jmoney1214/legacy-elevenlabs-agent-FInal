-- Empty disposable database only. Fail before creating anything on a nonempty public schema.
BEGIN;
DO $$
BEGIN
  IF EXISTS (SELECT 1 FROM pg_class WHERE relnamespace='public'::regnamespace AND relkind IN ('r','v','p','m','f'))
    OR to_regnamespace('riley_stage') IS NOT NULL THEN
    RAISE EXCEPTION 'Expected an empty rehearsal database';
  END IF;
END;
$$;
CREATE ROLE riley_rehearsal NOLOGIN NOINHERIT;
GRANT riley_rehearsal TO authenticator;
GRANT USAGE ON SCHEMA public TO riley_rehearsal;
CREATE TABLE public.inventory (
  item_id text PRIMARY KEY, description text NOT NULL, category text NOT NULL, price numeric(10,2) NOT NULL,
  qoh integer NOT NULL, in_stock boolean NOT NULL, is_allocated boolean NOT NULL
);
-- Numeric customer IDs match the six original tool contracts for this test fixture only.
CREATE TABLE public.customers (
  id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  phone text UNIQUE NOT NULL CHECK(phone ~ '^\+1[2-9][0-9]{2}55501[0-9]{2}$'),
  first_name text, last_name text, last_contact_at timestamptz,
  total_orders integer DEFAULT 0, total_spent numeric DEFAULT 0
);
CREATE TABLE public.customer_interactions (
  id uuid DEFAULT gen_random_uuid() PRIMARY KEY, customer_id bigint REFERENCES public.customers,
  channel text, direction text, summary text, outcome text, sentiment text, products_discussed text[],
  conversation_id text UNIQUE NOT NULL, caller_phone text, caller_name text, created_at timestamptz DEFAULT now()
);
CREATE TABLE public.customer_preferences (
  customer_id bigint PRIMARY KEY REFERENCES public.customers, preferred_spirits text[], preferred_wine text[],
  flavor_notes text[], brand_loyalties text[], price_range_min numeric, price_range_max numeric,
  behavioral_notes text, life_events jsonb, last_recommendations text[], do_not_suggest text[],
  delivery_preference text, notes text, updated_at timestamptz
);
CREATE TABLE public.restock_interest (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  customer_phone text NOT NULL CHECK(customer_phone ~ '^\+1[2-9][0-9]{2}55501[0-9]{2}$'),
  customer_name text, product_requested text NOT NULL, notes text, notified boolean DEFAULT false,
  created_at timestamptz DEFAULT now()
);
DO $$
DECLARE t text;
BEGIN
  FOREACH t IN ARRAY ARRAY['inventory','customers','customer_interactions','customer_preferences','restock_interest'] LOOP
    EXECUTE format('ALTER TABLE public.%I ENABLE ROW LEVEL SECURITY',t);
    EXECUTE format('REVOKE ALL ON public.%I FROM PUBLIC, anon, authenticated, service_role',t);
    EXECUTE format('CREATE POLICY fixture ON public.%I FOR ALL TO riley_rehearsal USING (true) WITH CHECK (true)',t);
  END LOOP;
END;
$$;
GRANT SELECT ON public.inventory TO riley_rehearsal;
GRANT SELECT, INSERT, UPDATE ON public.customers, public.customer_preferences TO riley_rehearsal;
GRANT SELECT, INSERT ON public.customer_interactions TO riley_rehearsal;
GRANT INSERT ON public.restock_interest TO riley_rehearsal;
CREATE FUNCTION public.search_inventory(search_query text) RETURNS SETOF public.inventory
  LANGUAGE sql STABLE SECURITY INVOKER SET search_path='' AS $$
  SELECT * FROM public.inventory WHERE description ILIKE '%' || search_query || '%'
    AND in_stock AND qoh>0 AND price>0 AND NOT is_allocated ORDER BY item_id LIMIT 5
$$;
CREATE FUNCTION public.get_customer_context(caller_phone text) RETURNS jsonb
  LANGUAGE sql STABLE SECURITY INVOKER SET search_path='' AS $$
  SELECT jsonb_build_object('customer',to_jsonb(c),'preferences',to_jsonb(p))
    FROM public.customers c LEFT JOIN public.customer_preferences p ON p.customer_id=c.id
    WHERE c.phone=caller_phone
$$;
REVOKE ALL ON FUNCTION public.search_inventory(text), public.get_customer_context(text) FROM PUBLIC, anon, authenticated, service_role;
GRANT EXECUTE ON FUNCTION public.search_inventory(text), public.get_customer_context(text) TO riley_rehearsal;
INSERT INTO public.inventory VALUES
  ('test-a','Test Cabernet','red wine',23.95,12,true,false),
  ('test-b','Sample Riesling','white wine',18,9,true,false);
COMMIT;
