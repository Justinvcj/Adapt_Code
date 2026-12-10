-- AdaptCode Database Schema for Supabase (PostgreSQL)

-- 1. Users Table
CREATE TABLE users (
    user_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    email TEXT UNIQUE NOT NULL,
    hashed_password TEXT NOT NULL,
    display_name TEXT,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP,
    role TEXT DEFAULT 'student' CHECK (role IN ('student', 'admin'))
);

-- 2. Problems Table
CREATE TABLE problems (
    problem_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    title TEXT NOT NULL,
    description TEXT NOT NULL, -- Markdown text
    concept_tag TEXT NOT NULL,
    difficulty_level TEXT NOT NULL CHECK (difficulty_level IN ('easy', 'medium', 'hard')),
    test_cases JSONB NOT NULL, -- JSON array of input-output pairs
    hint_text TEXT,
    solution_code TEXT,
    solution_explanation TEXT,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP
);

-- 3. Sessions Table
CREATE TABLE sessions (
    session_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    student_id UUID NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    session_number INT NOT NULL,
    started_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP,
    ended_at TIMESTAMP WITH TIME ZONE,
    total_problems_attempted INT DEFAULT 0
);

-- 4. Session Events Table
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

-- 5. Mastery Scores Table
CREATE TABLE mastery_scores (
    record_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    student_id UUID NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    concept_tag TEXT NOT NULL,
    mastery_probability NUMERIC(4,3) DEFAULT 0.000, -- From 0.0 to 1.0
    last_updated TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(student_id, concept_tag) -- Ensure one row per student per concept
);

-- 6. Agent State Table (LinUCB parameters)
CREATE TABLE global_agent_state (
    id INT PRIMARY KEY DEFAULT 1,
    a_matrices JSONB NOT NULL,
    b_vectors JSONB NOT NULL,
    last_updated TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP
);

-- 7. Active Problem State Table
CREATE TABLE active_problem_state (
    student_id UUID NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    problem_id UUID NOT NULL REFERENCES problems(problem_id) ON DELETE CASCADE,
    start_time NUMERIC NOT NULL,
    hint_used BOOLEAN DEFAULT FALSE,
    PRIMARY KEY (student_id, problem_id)
);

-- 8. Leaderboard RPC
-- Opt-in only (users.leaderboard_opt_in, default FALSE — see
-- migrations/008_leaderboard_opt_in.sql) and no longer returns user_id:
-- display_name + rank is enough for a leaderboard, and the previous version
-- exposed internal user_id to any unauthenticated caller (F-25).
CREATE OR REPLACE FUNCTION get_leaderboard_stats()
RETURNS TABLE (
    display_name TEXT,
    solved_count BIGINT,
    avg_mastery NUMERIC
) AS \$\$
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
\$\$ LANGUAGE plpgsql SET search_path = public, pg_temp;


-- 9. Explanations Table (Added via Fix N8)
CREATE TABLE IF NOT EXISTS explanations (
    explanation_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    session_event_id UUID NOT NULL REFERENCES session_events(event_id) ON DELETE CASCADE,
    user_id UUID NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    what_went_wrong TEXT,
    why_approach_fails TEXT,
    concept_to_review TEXT,
    status TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'completed', 'failed')),
    created_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_explanations_event_unique ON explanations(session_event_id);

-- 10. Users Table Alteration (Added via Fix N8)
ALTER TABLE users ADD COLUMN IF NOT EXISTS is_pro BOOLEAN DEFAULT FALSE;
ALTER TABLE users ADD COLUMN IF NOT EXISTS leaderboard_opt_in BOOLEAN NOT NULL DEFAULT FALSE;

-- 11. Performance Indexes (Added via Fix N6)
CREATE INDEX IF NOT EXISTS idx_session_events_student_id ON session_events(student_id);
CREATE INDEX IF NOT EXISTS idx_session_events_student_verdict ON session_events(student_id, final_verdict);
CREATE INDEX IF NOT EXISTS idx_mastery_scores_student_id ON mastery_scores(student_id);
CREATE INDEX IF NOT EXISTS idx_sessions_student_id ON sessions(student_id);
CREATE INDEX IF NOT EXISTS idx_sessions_student_started ON sessions(student_id, started_at DESC);
CREATE INDEX IF NOT EXISTS idx_global_agent_state_id ON global_agent_state(id);
CREATE INDEX IF NOT EXISTS idx_problems_concept_difficulty ON problems(concept_tag, difficulty_level);

-- 12. Starter Code (Fix missing column)
ALTER TABLE problems ADD COLUMN IF NOT EXISTS starter_code JSONB;

-- BKT Params Table
CREATE TABLE IF NOT EXISTS bkt_params (
    concept_tag TEXT PRIMARY KEY,
    l0 NUMERIC(4,3) NOT NULL,
    p_t NUMERIC(4,3) NOT NULL,
    p_g NUMERIC(4,3) NOT NULL,
    p_s NUMERIC(4,3) NOT NULL
);
