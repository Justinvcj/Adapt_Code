-- Adds structured examples/constraints storage to public.problems.
--
-- Root cause (found 2026-12-12/14, live browser pass): the original catalog
-- ingestion only ever copied the scraper's flat `description` string into
-- this table, and silently dropped the scraper's own separate `examples`
-- and `constraints` arrays (both present in problems_db/final_problems_db.json
-- for every LeetCode-derived problem). Because the scraper's `description`
-- field itself is just the problem's intro prose followed by bare
-- "Example 1:" / "Example 2:" / "Constraints:" section headers (the actual
-- example bodies and constraint bullets live in the sibling fields, by
-- design of that scraper), every problem's displayed description reads as
-- intro text, then a run of empty headers, then every example's Input/
-- Output/Explanation text mashed together with no structure, and the
-- "Constraints" section on the frontend always rendered empty -- a real,
-- catalog-wide content bug (confirmed on 442 of 473 rows) that had nothing
-- to do with grading correctness, so no prior QA pass (all of which checked
-- only grading) ever caught it.
--
-- backend/scripts/backfill_problem_examples.py backfills these two columns
-- and rewrites `description` to just the real intro text, for the 442 rows
-- that have a byte-identical match in problems_db/final_problems_db.json.
-- The other 31 rows are hand-authored "basic syntax" problems with no
-- LeetCode source and already-correct, example/constraint-free descriptions
-- -- left untouched.
alter table public.problems
    add column if not exists examples jsonb not null default '[]'::jsonb,
    add column if not exists constraints jsonb not null default '[]'::jsonb;
