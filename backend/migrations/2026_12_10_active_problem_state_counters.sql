-- Migration: 2026_12_10_active_problem_state_counters.sql
-- Description: F-01 (docs/roadmap/AUDIT_FINDINGS.md) — the frontend's
--              SubmitRequest only ever sends {problem_id, code, language};
--              hint_used/attempt_count/compile_error_count always take their
--              pydantic defaults, so the behavioural-penalty terms in
--              compute_effective_weight() and the LinUCB hint-rate/attempt
--              features (x[13]/x[14]) never reflect reality, and (F-02)
--              even if the frontend did send them, a client-supplied value
--              is trivially gameable (send attempt_count=1, hint_used=false
--              always).
--
--              active_problem_state already exists (one row per in-progress
--              student+problem, created by POST /api/start) and already has
--              a hint_used boolean nobody ever sets to true. This migration
--              adds the two missing running counters so the backend can
--              derive attempt_count and compile_error_count itself: both are
--              incremented server-side on every /api/submit call for that
--              problem (before this attempt is counted) and read back by
--              /api/submit instead of trusting req.attempt_count /
--              req.compile_error_count. The row is deleted once the problem
--              is solved or abandoned so a later re-attempt starts fresh.
--
-- Integrity: idempotent.

ALTER TABLE active_problem_state ADD COLUMN IF NOT EXISTS attempt_count INT NOT NULL DEFAULT 0;
ALTER TABLE active_problem_state ADD COLUMN IF NOT EXISTS compile_error_count INT NOT NULL DEFAULT 0;
