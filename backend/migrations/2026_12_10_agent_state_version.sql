-- Migration: 2026_12_10_agent_state_version.sql
-- Description: F-07 (docs/roadmap/AUDIT_FINDINGS.md) — agent_state is keyed
--              on student_id (schema already supports per-student rows; see
--              backend/migrations.sql's note "agent_state already uses
--              student_id as PRIMARY KEY, which is correct"), but
--              backend/app/routers/problems.py hardcodes the all-zero
--              sentinel UUID for every student, so every student shares one
--              global LinUCB bandit. The companion code change in this
--              commit keys agent_state on the real student_id.
--
--              That alone introduces a lost-update race: two concurrent
--              submits for the SAME student both read the row, both compute
--              A += outer(x,x) in Python (can't be pushed into SQL — the
--              LinUCB update needs numpy matrix ops), and whichever UPDATE
--              lands last silently overwrites the other's contribution.
--              A version column + conditional UPDATE ... WHERE version = :old
--              turns that into an optimistic-concurrency check: the app
--              retries (re-read, recompute, re-write) when the UPDATE
--              affects zero rows instead of losing the first writer's update.
--
-- Integrity: idempotent.

ALTER TABLE agent_state ADD COLUMN IF NOT EXISTS version BIGINT NOT NULL DEFAULT 0;
ALTER TABLE agent_state ADD COLUMN IF NOT EXISTS updated_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP;
