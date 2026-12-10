-- F-25: leaderboard was public, opt-out by default, and returned internal
-- user_id to anyone unauthenticated. Flip to opt-in (default FALSE), and
-- drop user_id from the RPC entirely — display_name + rank is enough for a
-- leaderboard, user_id has no legitimate client-side use here.
ALTER TABLE public.users ADD COLUMN IF NOT EXISTS leaderboard_opt_in BOOLEAN NOT NULL DEFAULT FALSE;

-- Keeps the function's existing invoker-rights/search_path hardening from
-- 2026_11_11_harden_security_definer_fns.sql — CREATE OR REPLACE FUNCTION
-- resets any config parameter not re-stated here, so SET search_path is
-- repeated rather than relying on the earlier ALTER FUNCTION to persist.
CREATE OR REPLACE FUNCTION get_leaderboard_stats()
RETURNS TABLE (
    display_name TEXT,
    solved_count BIGINT,
    avg_mastery NUMERIC
) AS $$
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
$$ LANGUAGE plpgsql SET search_path = public, pg_temp;
