-- Migration: 2026_12_15_rls_initplan_perf_fix2.sql
-- Description: Supabase advisor flagged 5 "Users can view own ..." SELECT
--              policies (session_events, explanations, agent_state,
--              active_problem_state, mastery_scores) as re-evaluating
--              auth.uid() once per row instead of once per query. An
--              earlier pass (2026_11_12_rls_initplan_perf.sql) fixed this
--              exact anti-pattern on other policies, but these 5 were
--              either created or re-created afterward (by later
--              student-write-lockdown / F-05 / F-07 migrations) without
--              picking up the (select auth.uid()) fix. Purely a query-plan
--              optimization -- the auth check itself (auth.uid() = owner
--              column) is unchanged, so this has no behavioral/security
--              effect, confirmed via DROP+CREATE POLICY with an identical
--              USING clause except for the wrapping.
--
-- Integrity: idempotent (DROP POLICY IF EXISTS + CREATE POLICY).

DROP POLICY IF EXISTS "Users can view own session events" ON session_events;
CREATE POLICY "Users can view own session events" ON session_events
  FOR SELECT USING ((select auth.uid()) = student_id);

DROP POLICY IF EXISTS "Users can view own explanations" ON explanations;
CREATE POLICY "Users can view own explanations" ON explanations
  FOR SELECT USING ((select auth.uid()) = user_id);

DROP POLICY IF EXISTS "Users can view own agent state" ON agent_state;
CREATE POLICY "Users can view own agent state" ON agent_state
  FOR SELECT USING ((select auth.uid()) = student_id);

DROP POLICY IF EXISTS "Users can view own active problem state" ON active_problem_state;
CREATE POLICY "Users can view own active problem state" ON active_problem_state
  FOR SELECT USING ((select auth.uid()) = student_id);

DROP POLICY IF EXISTS "Users can view own mastery scores" ON mastery_scores;
CREATE POLICY "Users can view own mastery scores" ON mastery_scores
  FOR SELECT USING ((select auth.uid()) = student_id);
