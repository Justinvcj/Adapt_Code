-- Migration: 2026_12_15_register_user_defense_in_depth.sql
-- Description: register_user() is only ever called server-side from
--              FastAPI's service_role client (register() in auth.py), which
--              has no auth.uid() of its own -- anon/authenticated are
--              already REVOKE'd from EXECUTE (2026_11_11_harden_security_
--              definer_fns.sql), so this function has no real exposure
--              today. This is a defense-in-depth assertion flagged in the
--              2026-11-11 security backlog (item 9): IF register_user is
--              ever exposed to `authenticated` for a self-service register
--              path, it must not let an authenticated caller insert a
--              users row for an arbitrary p_auth_uid that isn't their own.
--              auth.uid() is NULL under service_role (no JWT), so the
--              check only fires for a hypothetical future authenticated
--              caller -- it is a no-op today.
--
-- Integrity: idempotent (CREATE OR REPLACE).

CREATE OR REPLACE FUNCTION register_user(p_email text, p_display_name text, p_auth_uid uuid)
RETURNS void
    LANGUAGE plpgsql
    SECURITY DEFINER
    SET search_path = public, pg_temp
AS $$
BEGIN
  IF auth.uid() IS NOT NULL AND auth.uid() <> p_auth_uid THEN
    RAISE EXCEPTION 'cannot register a user profile for a different auth identity';
  END IF;
  INSERT INTO users(user_id, email, display_name) VALUES (p_auth_uid, p_email, p_display_name);
END;
$$;

REVOKE EXECUTE ON FUNCTION public.register_user(text, text, uuid) FROM PUBLIC, anon, authenticated;
GRANT  EXECUTE ON FUNCTION public.register_user(text, text, uuid) TO service_role;
