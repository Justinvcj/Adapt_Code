-- Migration: 2026_12_10_bandit_decisions.sql
-- Description: F-06/F-08 (docs/roadmap/AUDIT_FINDINGS.md) — the reward for
--              the problem a student just finished was being applied to the
--              action chosen for the student's NEXT problem, using a context
--              vector that already includes the outcome being rewarded.
--              Correct LinUCB requires logging, at decision time, which
--              action was chosen and in what context — then reading that
--              exact (action, context) back when the resulting problem's
--              outcome is known, and training on THAT pair, not whatever
--              the agent happens to be about to do next.
--
--              bandit_decisions is that log. One row is written each time
--              the agent picks an action that will determine the student's
--              next problem (end of /api/submit, and /api/next-problem).
--              When the student later submits THAT problem, the backend
--              atomically claims (consumes) the matching unconsumed row via
--              claim_bandit_decision() below and trains on its stored
--              action_idx/context — never on recomputed, after-the-fact
--              context.
--
--              claim_bandit_decision() uses `UPDATE ... WHERE decision_id IN
--              (SELECT ... FOR UPDATE)` so two concurrent submits for the
--              same (student, problem) can't both claim and double-train on
--              the same decision — exactly one claims it, the other gets no
--              rows back and skips the bandit update for that submission
--              (grading/mastery are unaffected either way; they don't depend
--              on this table).
--
-- Integrity: idempotent (CREATE TABLE IF NOT EXISTS, CREATE OR REPLACE
-- FUNCTION, DROP POLICY IF EXISTS + CREATE POLICY).

CREATE TABLE IF NOT EXISTS bandit_decisions (
    decision_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    student_id  UUID NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    problem_id  UUID NOT NULL REFERENCES problems(problem_id) ON DELETE CASCADE,
    action_idx  INT NOT NULL,
    context     JSONB NOT NULL,     -- the LinUCB feature vector x at decision time
    consumed    BOOLEAN NOT NULL DEFAULT FALSE,
    created_at  TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP
);

-- Looked up by (student_id, problem_id, consumed) on every submit; also by
-- age so a long-abandoned pending decision doesn't get claimed by an
-- unrelated later attempt at the same problem (handled in app code via
-- ORDER BY created_at DESC LIMIT 1 — most-recent decision wins).
CREATE INDEX IF NOT EXISTS idx_bandit_decisions_lookup
    ON bandit_decisions(student_id, problem_id, consumed, created_at DESC);

ALTER TABLE bandit_decisions ENABLE ROW LEVEL SECURITY;
-- Server-only table: no student-facing read/write use case, so no policies
-- are created (RLS-enabled-with-zero-policies denies all non-service_role
-- access, same pattern as audit_log/system_failures/problems — see
-- 2026_11_12_enable_rls_on_public_tables.sql). Only the backend's
-- service_role client touches this table.
REVOKE ALL ON bandit_decisions FROM PUBLIC, anon, authenticated;
GRANT ALL ON bandit_decisions TO service_role;

-- Atomically claim (mark consumed) the most recent pending decision for a
-- given student+problem, returning it so the caller can train on its exact
-- stored action_idx/context. Returns zero rows if there is no pending
-- decision (e.g. the student navigated directly to a problem the bandit
-- never recommended) or if a concurrent request already claimed it.
CREATE OR REPLACE FUNCTION claim_bandit_decision(p_student_id UUID, p_problem_id UUID)
RETURNS SETOF bandit_decisions AS $$
BEGIN
  RETURN QUERY
  UPDATE bandit_decisions
  SET consumed = TRUE
  WHERE decision_id = (
    SELECT decision_id FROM bandit_decisions
    WHERE student_id = p_student_id
      AND problem_id = p_problem_id
      AND consumed = FALSE
    ORDER BY created_at DESC
    LIMIT 1
    FOR UPDATE SKIP LOCKED
  )
  RETURNING *;
END;
$$ LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp;

REVOKE EXECUTE ON FUNCTION claim_bandit_decision(UUID, UUID) FROM PUBLIC, anon, authenticated;
GRANT  EXECUTE ON FUNCTION claim_bandit_decision(UUID, UUID) TO service_role;
