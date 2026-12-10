-- Migration: 2026_12_10_lock_down_student_writes.sql
-- Description: F-03/F-04 (see docs/roadmap/AUDIT_FINDINGS.md) — a signed-in
--              student's own Supabase JWT can write directly to PostgREST on
--              mastery_scores, session_events, agent_state,
--              active_problem_state and explanations today, because Supabase
--              grants INSERT/UPDATE/DELETE on public-schema tables to
--              `authenticated` by default and the existing RLS policies on
--              these tables are owner-scoped "FOR ALL" (not SELECT-only).
--              That lets a student forge their own mastery, fabricate
--              Accepted session_events, or reset active_problem_state's
--              start_time to beat the server's elapsed-time clamp.
--
-- Fix: revoke the table-level INSERT/UPDATE/DELETE grant from `authenticated`
-- entirely (table-level grants are checked before RLS policies, so this is
-- the real lock — RLS alone cannot stop a client with a legitimate owner-match
-- row). Keep SELECT so students can still read their own rows, and narrow
-- each existing "FOR ALL" policy down to SELECT so nothing stale references
-- INSERT/UPDATE/DELETE on these tables after the grant is gone. All writes to
-- these five tables now go exclusively through the backend's service_role
-- client (see backend/app/routers/problems.py, bkt.py); the companion code
-- change in this commit moves every remaining get_supabase_user() write on
-- these tables to new_supabase_admin().
--
-- bandit_decisions is included here too (introduced in this same commit
-- series) since it must never be client-writable either.
--
-- Integrity: idempotent. REVOKE/DROP POLICY/CREATE POLICY are all re-runnable.

-- mastery_scores
REVOKE INSERT, UPDATE, DELETE ON mastery_scores FROM authenticated;
DROP POLICY IF EXISTS "Users can update own mastery scores" ON mastery_scores;
DROP POLICY IF EXISTS "Users can view own mastery scores" ON mastery_scores;
CREATE POLICY "Users can view own mastery scores" ON mastery_scores
  FOR SELECT USING (auth.uid() = student_id);

-- session_events
REVOKE INSERT, UPDATE, DELETE ON session_events FROM authenticated;
DROP POLICY IF EXISTS "Users can insert own session events" ON session_events;
DROP POLICY IF EXISTS "Users can view own session events" ON session_events;
CREATE POLICY "Users can view own session events" ON session_events
  FOR SELECT USING (auth.uid() = student_id);

-- agent_state
REVOKE INSERT, UPDATE, DELETE ON agent_state FROM authenticated;
DROP POLICY IF EXISTS "Users can modify own agent state" ON agent_state;
DROP POLICY IF EXISTS "Users can view own agent state" ON agent_state;
CREATE POLICY "Users can view own agent state" ON agent_state
  FOR SELECT USING (auth.uid() = student_id);

-- active_problem_state
REVOKE INSERT, UPDATE, DELETE ON active_problem_state FROM authenticated;
DROP POLICY IF EXISTS "Users can modify own active problem state" ON active_problem_state;
DROP POLICY IF EXISTS "Users can view own active problem state" ON active_problem_state;
CREATE POLICY "Users can view own active problem state" ON active_problem_state
  FOR SELECT USING (auth.uid() = student_id);

-- explanations: students never write explanations directly (generated server-side
-- by the Gemini background task); only SELECT is legitimate for the owner.
REVOKE INSERT, UPDATE, DELETE ON explanations FROM authenticated;
DROP POLICY IF EXISTS "Users can insert own explanations" ON explanations;
DROP POLICY IF EXISTS "Users can update own explanations" ON explanations;
DROP POLICY IF EXISTS "Users can view own explanations" ON explanations;
CREATE POLICY "Users can view own explanations" ON explanations
  FOR SELECT USING (auth.uid() = user_id);
