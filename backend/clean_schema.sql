-- SUPERSEDED 2026-12-10: backend/schema.sql is now the consolidated,
-- live-verified source of truth. This file predates bkt_params,
-- login_attempts, audit_log, system_failures and all RLS policies, and its
-- DROP TABLE CASCADE statements would destroy the live 473-row problem
-- bank. Never run this against production. See backend/migrations/README.md.

-- AdaptCode Database Schema (Wipe and Recreate)

-- DROP EXISTING TABLES TO ENSURE CLEAN SLATE
DROP TABLE IF EXISTS active_problem_state CASCADE;
DROP TABLE IF EXISTS agent_state CASCADE;
DROP TABLE IF EXISTS mastery_scores CASCADE;
DROP TABLE IF EXISTS explanations CASCADE;
DROP TABLE IF EXISTS session_events CASCADE;
DROP TABLE IF EXISTS sessions CASCADE;
DROP TABLE IF EXISTS problems CASCADE;
DROP TABLE IF EXISTS users CASCADE;

-- 1. Users Table
CREATE TABLE users (
    user_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    email TEXT UNIQUE NOT NULL,
    hashed_password TEXT NOT NULL,
    display_name TEXT,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP,
    role TEXT DEFAULT 'student' CHECK (role IN ('student', 'admin')),
    is_pro BOOLEAN DEFAULT FALSE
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
    starter_code JSONB,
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
CREATE TABLE agent_state (
    student_id UUID PRIMARY KEY REFERENCES users(user_id) ON DELETE CASCADE,
    a_matrices JSONB NOT NULL, -- JSON serialized NumPy arrays
    b_vectors JSONB NOT NULL, -- JSON serialized NumPy arrays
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
CREATE OR REPLACE FUNCTION get_leaderboard_stats()
RETURNS TABLE (
    user_id UUID,
    display_name TEXT,
    solved_count BIGINT,
    avg_mastery NUMERIC
) AS $$
BEGIN
    RETURN QUERY
    SELECT 
        u.user_id,
        u.display_name,
        COUNT(DISTINCT e.problem_id) AS solved_count,
        COALESCE(AVG(m.mastery_probability), 0) AS avg_mastery
    FROM users u
    LEFT JOIN session_events e ON u.user_id = e.student_id AND e.final_verdict = 'Accepted'
    LEFT JOIN mastery_scores m ON u.user_id = m.student_id
    GROUP BY u.user_id, u.display_name
    HAVING COUNT(DISTINCT e.problem_id) > 0 OR COALESCE(AVG(m.mastery_probability), 0) > 0
    ORDER BY solved_count DESC, avg_mastery DESC
    LIMIT 50;
END;
$$ LANGUAGE plpgsql;

-- 9. Explanations Table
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

-- 11. Performance Indexes
CREATE INDEX IF NOT EXISTS idx_session_events_student_id ON session_events(student_id);
CREATE INDEX IF NOT EXISTS idx_session_events_student_verdict ON session_events(student_id, final_verdict);
CREATE INDEX IF NOT EXISTS idx_mastery_scores_student_id ON mastery_scores(student_id);
CREATE INDEX IF NOT EXISTS idx_sessions_student_id ON sessions(student_id);
CREATE INDEX IF NOT EXISTS idx_sessions_student_started ON sessions(student_id, started_at DESC);
CREATE INDEX IF NOT EXISTS idx_agent_state_student_id ON agent_state(student_id);
CREATE INDEX IF NOT EXISTS idx_problems_concept_difficulty ON problems(concept_tag, difficulty_level);
