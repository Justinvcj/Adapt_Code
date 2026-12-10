-- Migration: 2026_12_10_record_submission_rpc.sql
-- Description: F-11 (docs/roadmap/AUDIT_FINDINGS.md) — the submit pipeline
--              (mastery upsert -> session lookup/insert -> session_events
--              insert) was four separate PostgREST round trips from
--              backend/app/routers/problems.py. A crash, timeout, or 5xx
--              between any two of them leaves the student's data
--              inconsistent (e.g. mastery bumped with no matching
--              session_events row, or a new session row with no event in
--              it, or — worse for integrity — an event recorded without the
--              mastery update it was supposed to cause).
--
--              record_submission() does all three writes in one Postgres
--              function call, i.e. one transaction, one round trip: either
--              all three land or none do. It also resolves the race on
--              "does this student already have an open session" the
--              original Python had (two concurrent submits both seeing no
--              session and both creating session_number N) by taking a
--              transaction-scoped advisory lock keyed on the student id
--              first — pg_advisory_xact_lock auto-releases at transaction
--              end, so concurrent calls for the SAME student simply queue up
--              and run one after another; calls for different students never
--              contend (hashtext gives each student_id its own lock key).
--
--              The LinUCB bandit-state update is intentionally NOT folded
--              into this function — it needs numpy matrix inversion that
--              can't run inside plpgsql, so it stays a separate, Python-side
--              step with its own optimistic-concurrency guard (see
--              2026_12_10_agent_state_version.sql). Documented as a
--              deliberate scope boundary, not an oversight: the
--              mastery/session/event triple is the integrity-critical core
--              (it's what a student's reported progress IS); the bandit
--              state is a routing heuristic for picking the next problem,
--              and a dropped update there just means one LinUCB arm is
--              very slightly stale, not that the student's record is wrong.
--
-- Integrity: idempotent (CREATE OR REPLACE FUNCTION).

CREATE OR REPLACE FUNCTION record_submission(
    p_student_id           UUID,
    p_concept_tag          TEXT,
    p_mastery_probability  NUMERIC,
    p_problem_id           UUID,
    p_difficulty_level     TEXT,
    p_compile_errors       INT,
    p_time_on_task_seconds INT,
    p_hint_used            BOOLEAN,
    p_attempt_count        INT,
    p_final_verdict        TEXT,
    p_reward_signal        NUMERIC,
    p_abandoned            BOOLEAN DEFAULT FALSE
)
RETURNS TABLE(event_id UUID, session_id UUID) AS $$
DECLARE
    v_session_id UUID;
    v_next_num   INT;
    v_event_id   UUID;
BEGIN
    -- Serialize all submission transactions for this student. Held for the
    -- lifetime of this transaction only (xact-scoped), released automatically
    -- on COMMIT/ROLLBACK.
    PERFORM pg_advisory_xact_lock(hashtext(p_student_id::text));

    INSERT INTO mastery_scores (student_id, concept_tag, mastery_probability)
    VALUES (p_student_id, p_concept_tag, p_mastery_probability)
    ON CONFLICT (student_id, concept_tag)
    DO UPDATE SET mastery_probability = EXCLUDED.mastery_probability,
                  last_updated = CURRENT_TIMESTAMP;

    SELECT s.session_id INTO v_session_id
    FROM sessions s
    WHERE s.student_id = p_student_id
    ORDER BY s.started_at DESC
    LIMIT 1;

    IF v_session_id IS NULL THEN
        SELECT COALESCE(MAX(session_number), 0) + 1 INTO v_next_num
        FROM sessions
        WHERE student_id = p_student_id;

        INSERT INTO sessions (student_id, session_number)
        VALUES (p_student_id, v_next_num)
        RETURNING sessions.session_id INTO v_session_id;
    END IF;

    INSERT INTO session_events (
        session_id, student_id, problem_id, concept_tag, difficulty_level,
        compile_errors, time_on_task_seconds, hint_used, attempt_count,
        abandoned, final_verdict, reward_signal
    ) VALUES (
        v_session_id, p_student_id, p_problem_id, p_concept_tag, p_difficulty_level,
        p_compile_errors, p_time_on_task_seconds, p_hint_used, p_attempt_count,
        p_abandoned, p_final_verdict, p_reward_signal
    )
    RETURNING session_events.event_id INTO v_event_id;

    RETURN QUERY SELECT v_event_id, v_session_id;
END;
$$ LANGUAGE plpgsql SET search_path = public, pg_temp;

REVOKE EXECUTE ON FUNCTION record_submission(
    UUID, TEXT, NUMERIC, UUID, TEXT, INT, INT, BOOLEAN, INT, TEXT, NUMERIC, BOOLEAN
) FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION record_submission(
    UUID, TEXT, NUMERIC, UUID, TEXT, INT, INT, BOOLEAN, INT, TEXT, NUMERIC, BOOLEAN
) TO service_role;
