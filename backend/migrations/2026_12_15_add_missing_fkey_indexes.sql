-- Migration: 2026_12_15_add_missing_fkey_indexes.sql
-- Description: Supabase advisor flagged 5 foreign key columns with no
--              covering index: active_problem_state.problem_id,
--              bandit_decisions.problem_id, explanations.user_id,
--              session_events.problem_id, session_events.session_id.
--              An uncovered FK means every ON DELETE CASCADE on the
--              referenced row (users/problems/sessions) does a full
--              table scan on the referencing table to find rows to
--              cascade-delete, and any query filtering/joining on these
--              columns does the same. Purely additive -- no existing
--              query behavior changes, just adds an index Postgres can
--              use.
--
-- Integrity: idempotent (IF NOT EXISTS).

CREATE INDEX IF NOT EXISTS idx_active_problem_state_problem_id ON active_problem_state(problem_id);
CREATE INDEX IF NOT EXISTS idx_bandit_decisions_problem_id ON bandit_decisions(problem_id);
CREATE INDEX IF NOT EXISTS idx_explanations_user_id ON explanations(user_id);
CREATE INDEX IF NOT EXISTS idx_session_events_problem_id ON session_events(problem_id);
CREATE INDEX IF NOT EXISTS idx_session_events_session_id ON session_events(session_id);
