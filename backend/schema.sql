-- AdaptCode — Consolidated Database Schema (Supabase / PostgreSQL)
--
-- THIS FILE IS THE SINGLE SOURCE OF TRUTH FOR THE INTENDED SCHEMA.
--
-- Status: written 2026-12-10 by introspecting the LIVE production Supabase
-- project (id `mnsuaqcrvnocvgbfreei`, name "Adapt_Code") via the Supabase
-- MCP server's read-only `list_tables`/`execute_sql` tools (pg_catalog /
-- information_schema / pg_policies / pg_indexes / pg_constraint / pg_proc /
-- pg_trigger queries) — NOT by reading the migration files below and hoping
-- they add up. This file matches what is actually running in production as
-- of that date, with two caveats:
--   1. (Resolved 2026-12-12.) The `profiles` and `agent_params` tables used
--      to exist live but were never referenced anywhere in backend/app or
--      frontend/src. `profiles` was dropped in the Dec 10 roadmap sweep.
--      `agent_params` — a pre-LinUCB per-(student, action) table carrying a
--      single `student_id = 'pretrained_policy'` row set and a dangerously
--      permissive `USING (true) WITH CHECK (true)` RLS policy (world-readable
--      AND world-writable) — was confirmed still orphaned (owner's explicit
--      call: "drop it if it is of no use") and dropped via a direct migration
--      on 2026-12-12. The real per-student LinUCB state lives in the
--      `agent_state` table below, unaffected. See docs/PROJECT_HISTORY.md's
--      "Dec 12" entry and backend/migrations/README.md for the full writeup.
--   2. This file is schema-only (DDL). It does not attempt to reproduce the
--      473-row problem bank or the 12-row bkt_params seed data — those are
--      data, not schema, and are already live. See
--      backend/scripts/fix_meta_starter_mismatch.py and
--      backend/scripts/fix_design_pattern_problems.py for how the problem
--      bank reached its current shape, and production_schema.sql for a
--      (superseded, see its own header) bkt_params seed attempt.
--
-- Applying this file to a FRESH, empty Postgres database should reproduce
-- the live schema exactly (tables, columns, constraints, indexes, RLS
-- policies, functions, triggers). It is NOT idempotent against a database
-- that already has these objects (no `IF NOT EXISTS` on every statement,
-- deliberately — re-running stale migrations idempotently is exactly how
-- this project ended up with no single source of truth; see
-- backend/migrations/README.md).
--
-- Do NOT run this against the live production project. Use a fresh dev
-- project (see docs/roadmap/RUNBOOKS.md "F-22" for why that doesn't exist
-- yet) or a local Postgres instance to validate it.

-- ============================================================================
-- Extensions (confirmed live: pg_stat_statements, pgcrypto, plpgsql,
-- supabase_vault, uuid-ossp — the first four come with every Supabase
-- project; uuid-ossp is enabled but unused, every UUID default here uses
-- pgcrypto's gen_random_uuid()).
-- ============================================================================
CREATE EXTENSION IF NOT EXISTS pgcrypto;

-- ============================================================================
-- 1. users — mirrors auth.users; one row per account, created by
--    register_user() (SECURITY DEFINER, service_role-only) or the
--    OAuth callback. No `hashed_password` column — Supabase Auth owns
--    credentials; see migrations/004_drop_hashed_password.sql.
-- ============================================================================
CREATE TABLE users (
    user_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    email TEXT UNIQUE NOT NULL,
    display_name TEXT,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP,
    role TEXT DEFAULT 'student' CHECK (role IN ('student', 'admin')),
    is_pro BOOLEAN DEFAULT FALSE,
    stripe_customer_id VARCHAR,
    leaderboard_opt_in BOOLEAN NOT NULL DEFAULT FALSE
);

ALTER TABLE users ENABLE ROW LEVEL SECURITY;

CREATE POLICY "Users can only select their own profile" ON users
  FOR SELECT USING ((select auth.uid()) = user_id);

-- Role changes are blocked by the trigger below, not by the UPDATE policy's
-- WITH CHECK alone (defense in depth — see fix_role_escalation.sql).
CREATE POLICY "Users can update their own profile (except role)" ON users
  FOR UPDATE USING ((select auth.uid()) = user_id)
  WITH CHECK ((select auth.uid()) = user_id);

CREATE OR REPLACE FUNCTION prevent_role_self_edit() RETURNS trigger
    LANGUAGE plpgsql
    SET search_path = public, pg_temp
AS $$
BEGIN
  IF NEW.role IS DISTINCT FROM OLD.role THEN
    RAISE EXCEPTION 'role changes are not permitted via direct update';
  END IF;
  RETURN NEW;
END;
$$;

CREATE TRIGGER users_block_role_self_edit
  BEFORE UPDATE ON users
  FOR EACH ROW
  WHEN (current_setting('request.jwt.claims', true)::jsonb ->> 'role' <> 'service_role')
  EXECUTE FUNCTION prevent_role_self_edit();

CREATE OR REPLACE FUNCTION register_user(p_email text, p_display_name text, p_auth_uid uuid)
RETURNS void
    LANGUAGE plpgsql
    SECURITY DEFINER
    SET search_path = public, pg_temp
AS $$
BEGIN
  INSERT INTO users(user_id, email, display_name) VALUES (p_auth_uid, p_email, p_display_name);
END;
$$;

REVOKE EXECUTE ON FUNCTION register_user(text, text, uuid) FROM PUBLIC, anon, authenticated;
GRANT  EXECUTE ON FUNCTION register_user(text, text, uuid) TO service_role;

CREATE OR REPLACE FUNCTION promote_user_to_admin(target_user uuid)
RETURNS void
    LANGUAGE plpgsql
    SECURITY DEFINER
    SET search_path = public, pg_temp
AS $$
BEGIN
  IF (SELECT role FROM users WHERE user_id = auth.uid()) <> 'admin' THEN
    RAISE EXCEPTION 'only admins may promote users';
  END IF;
  UPDATE users SET role = 'admin' WHERE user_id = target_user;
END;
$$;

REVOKE EXECUTE ON FUNCTION promote_user_to_admin(uuid) FROM PUBLIC, anon;
GRANT  EXECUTE ON FUNCTION promote_user_to_admin(uuid) TO authenticated, service_role;

-- ============================================================================
-- 2. problems — the curriculum (473 live rows). service_role-only: RLS is
--    enabled with ZERO policies, so only the backend's service_role key can
--    read or write this table. NOT world-readable, despite an earlier
--    version of this comment claiming otherwise (that claim described a
--    `"problems readable by anyone" FOR SELECT TO public USING (true)`
--    policy applied directly to production on 2026-12-09 to fix every real
--    submission 404ing — see docs/PROJECT_HISTORY.md "Dec 9 (night)"
--    Finding B). That policy was a mistake kept alive by its own comment:
--    `solution_code` and hidden `test_cases` are columns on this same row,
--    and Postgres RLS can't filter columns — "world-readable" at the row
--    level meant the reference solution and every hidden test case were
--    readable by anyone with the anon or an authenticated JWT straight off
--    PostgREST, bypassing the backend's _strip_answer_fields() entirely
--    (AUDIT_FINDINGS.md F-19/F-20). Dropped by
--    2026_12_12_lock_down_problems_select.sql; the 404 it was "fixing" is
--    fixed properly instead, by switching every student-reachable backend
--    read of this table (get_problem()/get_unsolved_problem()/
--    run_diagnostic() in app/routers/problems.py, get_potd() in
--    app/routers/potd.py) off the user-JWT client and onto service_role,
--    same as this table's writes already were.
-- ============================================================================
CREATE TABLE problems (
    problem_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    title TEXT NOT NULL,
    description TEXT NOT NULL,
    concept_tag TEXT NOT NULL,
    difficulty_level TEXT NOT NULL CHECK (difficulty_level IN ('easy', 'medium', 'hard')),
    test_cases JSONB NOT NULL,
    hint_text TEXT,
    solution_code TEXT,
    solution_explanation TEXT,
    starter_code JSONB,
    -- examples/constraints (2026_12_14_add_problem_examples_constraints.sql):
    -- the scraper's own structured fields, dropped by the original ingestion
    -- (which only copied `description`) -- see that migration's header for
    -- the full story. `description` itself was rewritten at the same time to
    -- just the real intro prose, for every row with a LeetCode-source match.
    examples JSONB NOT NULL DEFAULT '[]'::jsonb,
    constraints JSONB NOT NULL DEFAULT '[]'::jsonb,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX idx_problems_concept_difficulty ON problems(concept_tag, difficulty_level);

ALTER TABLE problems ENABLE ROW LEVEL SECURITY;

-- No policies at all (SELECT included): every read AND write on `problems`
-- is service_role-only. The admin router and every student-facing endpoint
-- alike read/write with get_supabase_admin()/new_supabase_admin(), which
-- bypasses RLS; application code is responsible for only ever returning
-- public-safe columns (_strip_answer_fields() in app/routers/problems.py).

-- ============================================================================
-- 3. sessions — grouped practice sessions, one row per "session" of problems.
-- ============================================================================
CREATE TABLE sessions (
    session_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    student_id UUID NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    session_number INT NOT NULL,
    started_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP,
    ended_at TIMESTAMP WITH TIME ZONE,
    total_problems_attempted INT DEFAULT 0
);

CREATE INDEX idx_sessions_student_id ON sessions(student_id);
CREATE INDEX idx_sessions_student_started ON sessions(student_id, started_at DESC);

ALTER TABLE sessions ENABLE ROW LEVEL SECURITY;

CREATE POLICY "Users can view own sessions" ON sessions
  FOR SELECT USING ((select auth.uid()) = student_id);
CREATE POLICY "Users can insert own sessions" ON sessions
  FOR INSERT WITH CHECK ((select auth.uid()) = student_id);

-- ============================================================================
-- 4. session_events — granular per-submission telemetry; the dataset BKT
--    and LinUCB learn from.
--    NOTE: the live CHECK on final_verdict does NOT include 'Pending' —
--    migrations.sql (Phase 5) proposed adding it but was never applied to
--    production. Kept matching live reality here; see
--    backend/migrations/README.md.
-- ============================================================================
CREATE TABLE session_events (
    event_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    session_id UUID NOT NULL REFERENCES sessions(session_id) ON DELETE CASCADE,
    student_id UUID NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    problem_id UUID NOT NULL REFERENCES problems(problem_id) ON DELETE CASCADE,
    concept_tag TEXT NOT NULL,
    difficulty_level TEXT NOT NULL CHECK (difficulty_level IN ('easy', 'medium', 'hard')),
    compile_errors INT DEFAULT 0,
    time_on_task_seconds INT NOT NULL,
    hint_used BOOLEAN DEFAULT FALSE,
    attempt_count INT DEFAULT 1,
    abandoned BOOLEAN DEFAULT FALSE,
    final_verdict TEXT CHECK (final_verdict IN ('Accepted', 'Wrong Answer', 'Runtime Error', 'Compilation Error', 'Time Limit Exceeded', 'Abandoned')),
    reward_signal NUMERIC,
    timestamp TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX idx_session_events_student_id ON session_events(student_id);
CREATE INDEX idx_session_events_student_verdict ON session_events(student_id, final_verdict);

ALTER TABLE session_events ENABLE ROW LEVEL SECURITY;

CREATE POLICY "Users can view own session events" ON session_events
  FOR SELECT USING ((select auth.uid()) = student_id);
CREATE POLICY "Users can insert own session events" ON session_events
  FOR INSERT WITH CHECK ((select auth.uid()) = student_id);

-- ============================================================================
-- 5. mastery_scores — BKT state, one row per (student, concept).
-- ============================================================================
CREATE TABLE mastery_scores (
    record_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    student_id UUID NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    concept_tag TEXT NOT NULL,
    mastery_probability NUMERIC(4,3) DEFAULT 0.000,
    last_updated TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(student_id, concept_tag)
);

CREATE INDEX idx_mastery_scores_student_id ON mastery_scores(student_id);

ALTER TABLE mastery_scores ENABLE ROW LEVEL SECURITY;

CREATE POLICY "Users can view own mastery scores" ON mastery_scores
  FOR SELECT USING ((select auth.uid()) = student_id);
CREATE POLICY "Users can update own mastery scores" ON mastery_scores
  FOR ALL USING ((select auth.uid()) = student_id);

-- ============================================================================
-- 6. agent_state — LinUCB's per-student A/b matrices, keyed by student_id.
--    NOTE: this is NOT the old "global_agent_state" (single row, id=1)
--    design that an earlier draft of this file had — that table does not
--    exist live. It is also distinct from the orphaned `agent_params`
--    table (see header).
-- ============================================================================
CREATE TABLE agent_state (
    student_id UUID PRIMARY KEY REFERENCES users(user_id) ON DELETE CASCADE,
    a_matrices JSONB NOT NULL,
    b_vectors JSONB NOT NULL,
    last_updated TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX idx_agent_state_student_id ON agent_state(student_id);

ALTER TABLE agent_state ENABLE ROW LEVEL SECURITY;

CREATE POLICY "Users can view own agent state" ON agent_state
  FOR SELECT USING ((select auth.uid()) = student_id);
CREATE POLICY "Users can modify own agent state" ON agent_state
  FOR ALL USING ((select auth.uid()) = student_id);

-- ============================================================================
-- 7. active_problem_state — replaces an in-memory dict; tracks the problem a
--    student currently has open, so start-time/hint-used survive a restart.
-- ============================================================================
CREATE TABLE active_problem_state (
    student_id UUID NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    problem_id UUID NOT NULL REFERENCES problems(problem_id) ON DELETE CASCADE,
    start_time NUMERIC NOT NULL,
    hint_used BOOLEAN DEFAULT FALSE,
    PRIMARY KEY (student_id, problem_id)
);

ALTER TABLE active_problem_state ENABLE ROW LEVEL SECURITY;

CREATE POLICY "Users can view own active problem state" ON active_problem_state
  FOR SELECT USING ((select auth.uid()) = student_id);
CREATE POLICY "Users can modify own active problem state" ON active_problem_state
  FOR ALL USING ((select auth.uid()) = student_id);

-- ============================================================================
-- 8. explanations — Gemini post-mortems for a wrong submission, polled by
--    the frontend until status flips from 'pending'.
-- ============================================================================
CREATE TABLE explanations (
    explanation_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    session_event_id UUID NOT NULL REFERENCES session_events(event_id) ON DELETE CASCADE,
    user_id UUID NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    what_went_wrong TEXT,
    why_approach_fails TEXT,
    concept_to_review TEXT,
    status TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'completed', 'failed')),
    created_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP
);

CREATE UNIQUE INDEX idx_explanations_event_unique ON explanations(session_event_id);

ALTER TABLE explanations ENABLE ROW LEVEL SECURITY;

CREATE POLICY "Users can view own explanations" ON explanations
  FOR SELECT USING ((select auth.uid()) = user_id);
CREATE POLICY "Users can insert own explanations" ON explanations
  FOR INSERT WITH CHECK ((select auth.uid()) = user_id);
CREATE POLICY "Users can update own explanations" ON explanations
  FOR UPDATE USING ((select auth.uid()) = user_id);

-- ============================================================================
-- 9. bkt_params — per-concept Bayesian Knowledge Tracing calibration
--    constants (l0, p_t, p_g, p_s), read by backend/app/services/bkt.py.
--    World-readable (non-sensitive tuning constants, same idiom as
--    `problems`); writes are admin/service_role-only by omission of a write
--    policy. This SELECT policy, like problems', has no committed migration
--    file — see backend/migrations/README.md "Gaps".
-- ============================================================================
CREATE TABLE bkt_params (
    concept_tag TEXT PRIMARY KEY,
    l0 NUMERIC(4,3) NOT NULL,
    p_t NUMERIC(4,3) NOT NULL,
    p_g NUMERIC(4,3) NOT NULL,
    p_s NUMERIC(4,3) NOT NULL
);

ALTER TABLE bkt_params ENABLE ROW LEVEL SECURITY;

CREATE POLICY "bkt_params readable by anyone" ON bkt_params
  FOR SELECT TO public USING (true);

-- ============================================================================
-- 10. login_attempts — per-email failed-login counters + lockout, used by
--     backend/app/services/login_lockout.py. Backend-only: RLS on, zero
--     policies (only service_role / direct psycopg2 can touch it).
-- ============================================================================
CREATE TABLE login_attempts (
    email TEXT PRIMARY KEY,
    failed_count INT NOT NULL DEFAULT 0,
    first_failed_at TIMESTAMPTZ,
    locked_until TIMESTAMPTZ
);

CREATE INDEX idx_login_attempts_locked_until ON login_attempts(locked_until);

ALTER TABLE login_attempts ENABLE ROW LEVEL SECURITY;
-- No policies: service_role bypasses RLS; anon/authenticated get nothing.

-- ============================================================================
-- 11. audit_log — append-only security/ops log, written by the backend's
--     own new_supabase_admin() client (never the shared singleton — that
--     was the Dec 9 "permission denied" bug's root cause). RLS on, zero
--     policies — deliberately locked to service_role, not "misconfigured."
--     NOTE: migrations/006 and 007 attempted a different design (an
--     INSERT-for-everyone policy, then disabling RLS entirely) — NEITHER
--     matches live reality. Live state matches the ORIGINAL
--     create_audit_log.sql + 2026_11_12_enable_rls_on_public_tables.sql
--     combination below. See backend/migrations/README.md "Gaps".
-- ============================================================================
CREATE TABLE audit_log (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    ts TIMESTAMPTZ DEFAULT now(),
    actor UUID,
    action TEXT NOT NULL,
    target UUID,
    metadata JSONB
);

ALTER TABLE audit_log ENABLE ROW LEVEL SECURITY;
-- No policies: service_role bypasses RLS; anon/authenticated get nothing.

-- ============================================================================
-- 12. system_failures — operational failure log (e.g. offline-fallback
--     triggers). Same "RLS on, zero policies" idiom as audit_log.
-- ============================================================================
CREATE TABLE system_failures (
    id SERIAL PRIMARY KEY,
    stage TEXT NOT NULL,
    occurred_at TIMESTAMPTZ DEFAULT now(),
    context JSONB
);

ALTER TABLE system_failures ENABLE ROW LEVEL SECURITY;
-- No policies: service_role bypasses RLS; anon/authenticated get nothing.

-- ============================================================================
-- 13. get_leaderboard_stats() — RPC behind the leaderboard UI.
-- Opt-in only (users.leaderboard_opt_in, default FALSE — see
-- migrations/008_leaderboard_opt_in.sql) and no longer returns user_id:
-- display_name + rank is enough, and the previous version exposed internal
-- user_id to any unauthenticated caller (F-25, fixed 2026-12-10).
-- ============================================================================
CREATE OR REPLACE FUNCTION get_leaderboard_stats()
RETURNS TABLE (
    display_name TEXT,
    solved_count BIGINT,
    avg_mastery NUMERIC
)
    LANGUAGE plpgsql
    SET search_path = public, pg_temp
AS $$
BEGIN
    RETURN QUERY
    SELECT
        u.display_name,
        COUNT(DISTINCT e.problem_id) AS solved_count,
        COALESCE(AVG(m.mastery_probability), 0) AS avg_mastery
    FROM users u
    LEFT JOIN session_events e ON u.user_id = e.student_id AND e.final_verdict = 'Accepted'
    LEFT JOIN mastery_scores m ON u.user_id = m.student_id
    WHERE u.leaderboard_opt_in = TRUE
    GROUP BY u.user_id, u.display_name
    HAVING COUNT(DISTINCT e.problem_id) > 0 OR COALESCE(AVG(m.mastery_probability), 0) > 0
    ORDER BY solved_count DESC, avg_mastery DESC
    LIMIT 50;
END;
$$;
