# Migration ledger — what actually ran, in what order, against production

**Written 2026-12-10**, by cross-checking every SQL file in this repo
against a live, read-only introspection of the production Supabase project
(`mnsuaqcrvnocvgbfreei`, "Adapt_Code") via the Supabase MCP server
(`list_tables`, `execute_sql` against `pg_policies`/`pg_indexes`/
`pg_constraint`/`pg_proc`/`pg_trigger`). **Nothing was applied, changed, or
reverted in production to write this file** — it is a record of what is
already true, not a plan.

`../schema.sql` is the consolidated, accurate-as-of-today schema. Treat this
file as its appendix: the paper trail of how production got there, including
the parts of that trail that are wrong, abandoned, or missing entirely.

## How to read the table

- **Applied?** — `yes` means introspection confirms its effect is live.
  `NO` means introspection confirms its effect is *not* live (the file was
  never run, or was run and later undone). `n/a` means the file is a
  one-shot data/ops script, not a schema change.
- Order is chronological intent, not alphabetical. Where two files conflict
  (006/007 vs. the Nov 12 migration), the live database is the tiebreaker,
  and `schema.sql` reflects the live side.

| # | File | Applied? | What it does | Live reality |
|---|---|---|---|---|
| 1 | `create_audit_log.sql` | yes (superseded) | Creates `audit_log` with RLS + an "insert for everyone" policy + explicit deny-read/update/delete policies. | Table exists, RLS on — but the policies this file creates are **not** present live; see #9/#10 below. |
| 2 | `atomic_register.sql` | yes | Creates `register_user(email, display_name, auth_uid)`, `SECURITY DEFINER`. | Function exists live, matching this file (plus the search_path pinning from #7). |
| 3 | `fix_role_escalation.sql` | yes | Drops the old broad UPDATE policy on `users`; adds `prevent_role_self_edit()` + trigger; re-adds a narrower UPDATE policy; adds `promote_user_to_admin()`. | All four objects exist live, matching this file. |
| 4 | `002_testcases_not_empty.sql` | **NO** | `ALTER TABLE problems ADD CONSTRAINT problems_testcases_nonempty CHECK (jsonb_array_length(test_cases) > 0)`. | `pg_constraint` on `problems` has only `problems_difficulty_level_check` live — this CHECK constraint **does not exist**. Never applied, or applied then dropped with no record either way. |
| 5 | `003_system_failures.sql` | yes | Creates `system_failures`. | Table exists live, matching this file (RLS/policies added later by #8). |
| 6 | `004_drop_hashed_password.sql` | yes | Drops `users.hashed_password`. | Column confirmed absent live. |
| 7 | `005_add_is_pro.sql` | yes | Adds `users.is_pro`, `users.stripe_customer_id`. | Both columns present live. |
| 8 | `006_fix_audit_log_policies.sql` | **NO** | Drops old audit_log policies, adds `allow_audit_inserts` (INSERT, `WITH CHECK (true)`, to `public`), grants INSERT to `authenticated, anon, service_role`. | `pg_policies` for `audit_log` is **empty** live — no `allow_audit_inserts` policy exists. Not applied, or applied then undone by #10. |
| 9 | `007_audit_log_grants.sql` | **NO** | **Disables** RLS on `audit_log`, drops all its policies, revokes PUBLIC/anon/authenticated access, grants INSERT+SELECT to `service_role` only. | Live `audit_log` has RLS **enabled** (`rls_enabled: true`) — the opposite of what this file does. Not applied, or applied and then overridden by #10, which re-enables RLS. This file and #10 are mutually exclusive outcomes; #10 won. |
| 10 | `2026_11_11_login_attempts.sql` | yes | Creates `login_attempts`, index on `locked_until`, enables RLS (no policies). | Table, index, and RLS-on-zero-policies all confirmed live. |
| 11 | `2026_11_11_harden_security_definer_fns.sql` | yes | Locks `register_user`/`promote_user_to_admin` to `service_role`-only EXECUTE; pins `search_path` on 4 functions. | `pg_proc` definitions for all 4 functions show `SET search_path TO 'public', 'pg_temp'` live, matching this file. |
| 12 | `2026_11_12_enable_rls_on_public_tables.sql` | yes | Enables RLS (zero policies) on `audit_log`, `system_failures`, `problems`. | `audit_log` and `system_failures` confirmed RLS-on/zero-policies live. `problems` has RLS on but is **not** zero-policies anymore — see #13, which came later and added one. |
| 13 | **(missing file)** `009_add_problems_select_policy` | **superseded 2026-12-12** | Per `docs/PROJECT_HISTORY.md` "Dec 9 (night)" Finding B: a single additive `problems FOR SELECT TO public USING (true)` policy, applied directly to production with the owner's sign-off, to fix the bug where RLS-enabled-zero-policies on `problems` made every real submission 404. | This was the AUDIT_FINDINGS.md F-19/F-20 root cause: the policy made `solution_code` and hidden `test_cases` readable by anyone with the anon/authenticated key via raw PostgREST, bypassing the backend's `_strip_answer_fields()` entirely (RLS can't filter columns, only rows). `2026_12_12_lock_down_problems_select.sql` drops this policy; `problems` is back to zero-policies/service_role-only, and the 404 this was "fixing" is fixed properly instead (every student-reachable backend read of `problems` now goes through the service_role client — see that migration's header comment). |
| 14 | **(no file at all)** `bkt_params` SELECT policy | yes, **undocumented anywhere** | A `"bkt_params readable by anyone"` policy (`SELECT`, `qual: true`). | Confirmed live via `pg_policies`. No migration file, no `PROJECT_HISTORY.md` mention, nothing. Likely added ad hoc in the same session as #13 (both are "make a backend-only-by-default table world-readable" fixes) but there is zero paper trail. Documented inline in `schema.sql`; flagging here so it isn't lost again. |
| 15 | `2026_11_12_rls_initplan_perf.sql` | yes | Rewrites ~15 policies' `auth.uid()` calls as `(select auth.uid())` for the Postgres planner (performance only, same predicate). | `pg_policies.qual` for every listed policy shows the `(select auth.uid())` form live. Confirmed applied. |
| 16 | **(unnamed)** `bkt_params` table creation | yes | `backend/schema.sql` (the pre-2026-12-10 version of this very file) had `CREATE TABLE IF NOT EXISTS bkt_params (...)` with columns `l0, p_t, p_g, p_s`. Not a dated migration — just appended to the bottom of the live schema dump. | Table exists live with exactly these column names/types. The seed data (12 rows) was loaded by a script, not a committed migration — see `docs/PROJECT_HISTORY.md` "Dec 9 (evening)" Finding 2. |

## Pending migrations — prepared 2026-12-10, NOT yet applied anywhere

Written by three parallel sessions the same day this ledger was written.
None of these have been run against production (the only Supabase project
that exists — see "Orphaned live objects" below re: F-22, there is no
separate dev project). Apply only with the owner's explicit go-ahead, in
this order (later ones depend on earlier ones' tables/columns):

| # | File | What it does |
|---|---|---|
| 1 | `2026_12_10_lock_down_student_writes.sql` | Revokes INSERT/UPDATE/DELETE on `mastery_scores`/`session_events`/`agent_state`/`active_problem_state`/`explanations` from `authenticated`; narrows their RLS policies to SELECT-only. Closes F-03/F-04 (a signed-in student could otherwise write their own mastery/events directly via PostgREST). |
| 2 | `2026_12_10_agent_state_version.sql` | Adds `version`/`updated_at` to `agent_state`, for optimistic-concurrency updates (F-07). |
| 3 | `2026_12_10_bandit_decisions.sql` | New table + `claim_bandit_decision()` RPC (atomic claim via `FOR UPDATE SKIP LOCKED`) — makes the LinUCB reward get attributed to the decision that actually caused it (F-06/F-08), not the next one. |
| 4 | `2026_12_10_active_problem_state_counters.sql` | Adds `attempt_count`/`compile_error_count` to `active_problem_state`, so the backend can derive real telemetry server-side instead of trusting the client (F-01/F-02). |
| 5 | `2026_12_10_record_submission_rpc.sql` | `record_submission()` function: mastery upsert + session find-or-create + session_events insert as one transaction, serialized per-student via an advisory lock (F-11 — the submit pipeline wasn't atomic before this). |
| 6 | `008_leaderboard_opt_in.sql` | Adds `users.leaderboard_opt_in` (default FALSE) and redefines `get_leaderboard_stats()` to filter on it and stop returning `user_id` (F-25 — the leaderboard was public, opt-out by default, and leaked an internal id). |

`backend/schema.sql` already reflects the end state all 6 of these produce
(it was updated in this same merge) — these files are how to get a live
database that doesn't have them yet to match it. Full context, verification
queries, and what each session proved before handing this off are in each
track's hand-over note (ask the owner/orchestrating session for them;
they're not committed to the repo).

## Applied 2026-12-12

| # | File | What it does |
|---|---|---|
| 1 | `2026_12_12_lock_down_problems_select.sql` | Drops the undocumented `"problems readable by anyone"` SELECT policy (ledger #13 above) and revokes the stray INSERT/UPDATE/DELETE/TRUNCATE grants to `anon`/`authenticated` on `problems`. Closes AUDIT_FINDINGS.md F-19/F-20: that policy let anyone with the anon or an authenticated JWT read `solution_code` and hidden `test_cases` straight off PostgREST. Applied directly to production (via the Supabase MCP server, with the owner's sign-off) *and* committed here, unlike #13 — confirmed live via `pg_policies`/`information_schema.role_table_grants` before and after. |

`backend/app/routers/problems.py` (`get_problem`/`get_unsolved_problem`/
`run_diagnostic`) and `backend/app/routers/potd.py` (`get_potd`) were
updated in the same change to read `problems` via the service_role client
instead of the user-JWT one, since the dropped policy was the only thing
that let the user-JWT client read this table at all.

## Applied 2026-12-14

| # | File | What it does |
|---|---|---|
| 1 | `2026_12_14_add_problem_examples_constraints.sql` | Adds `examples jsonb`/`constraints jsonb` (both `not null default '[]'`) to `problems`. Found via a live browser pass: the original catalog ingestion only ever copied the scraper's flat `description` field, silently dropping its separate `examples`/`constraints` arrays — every affected problem's description read as intro prose followed by bare "Example 1:"/"Example 2:"/"Constraints:" headers with nothing under them, and the frontend's Constraints section always rendered empty. Backfilled for all 442 of 473 rows that have a byte-identical match in `problems_db/final_problems_db.json` via `backend/scripts/backfill_problem_examples.py` (the other 31 are hand-authored "basic syntax" problems with no LeetCode source, already correct, left untouched); `description` was rewritten in the same pass to just the real intro text. No backend code change needed — `/api/problems/{id}` already does `select("*")` + `_strip_answer_fields()`, so the new columns flow through automatically. Applied directly to production via the Supabase MCP server, verified live (442/442 rows now have non-empty `examples`/`constraints`). |

## Files in this repo that were never applied to production as written

- **`backend/clean_schema.sql`** — a "wipe and recreate" script (drops 8
  tables, recreates them). Its `agent_state` design (per-student PK) is
  *closer* to live reality than `schema.sql`'s pre-2026-12-10
  `global_agent_state` (single global row) was, but this file is still
  stale: it has no `bkt_params`, `login_attempts`, `audit_log`,
  `system_failures`, no RLS at all, and would destroy the 473-row problem
  bank and every other live table if ever run against production. **Never
  run this against production.** Kept for historical reference only; a
  banner comment was added to the top of the file pointing here.
- **`backend/migrations.sql`** ("Phase 5 Schema Migrations") — creates
  `active_problem_state` (now redundant, that table already exists) and
  attempts to widen `session_events.final_verdict`'s CHECK to add
  `'Pending'`. Confirmed via `pg_constraint` that the live CHECK does
  **not** include `'Pending'` — this file's second statement was never
  applied, or the constraint was later recreated without it. If the
  intent to support a `'Pending'` verdict is still live, it needs
  re-applying; if not, this file should just be deleted. Flagging for the
  owner rather than guessing.
- **`/production_schema.sql`** (repo root) — a "bootstrapper" that creates
  its *own* version of `bkt_params` with different column names/types
  (`"L0" double precision`, `"T"`, `"S"`, `"G"` — capitalized, double
  precision) than the one actually live (`l0 numeric(4,3)`, `p_t`, `p_g`,
  `p_s` — lowercase). It also creates `agent_state` with a hardcoded
  all-zero-UUID "global dummy row" design that doesn't match the live
  per-student table either. **This file was never applied as written** —
  if it had been, `bkt_params` would have different column names today.
  It appears to be an earlier draft/exploration superseded by what
  actually shipped. Kept for historical reference; banner added.
- **`backend/apply_rls.sql`** — mostly accurate (the live policies for
  `mastery_scores`, `session_events`, `sessions`, `active_problem_state`,
  `agent_state`, `users`, `explanations` all match what this file would
  produce), **but it is incomplete**: it has no policy for `problems` or
  `bkt_params` (both now world-readable live, see #13/#14 above), and its
  comment at the bottom ("the `problems` table stays public for SELECT
  since every student fetches it... Our backend already strips hidden
  test_cases") describes the *intent* without the file actually
  containing that policy. Banner added pointing here.

## Orphaned live objects — `profiles` dropped in the Dec 10 roadmap sweep, `agent_params` dropped 2026-12-12

Two tables used to live in production without being referenced anywhere in
`backend/app/` or `frontend/src/` (confirmed by grep — zero matches for
either table name). Both are now gone:

- **`public.profiles`** — `id uuid PK → auth.users(id)`, `display_name`,
  `created_at`, `current_concept_focus`, `total_problems_attempted`,
  `total_problems_solved`. 0 rows. RLS on with a single policy
  `"Enable all for authenticated users"` (`ALL`, `qual: true`,
  `with_check: true`) — any authenticated user could read or write any
  row in this table, including other users' rows, since the policy didn't
  scope by `auth.uid()`. Looked like Supabase's default "profiles"
  scaffold table from when Auth was first set up, before the app settled
  on `public.users` as the profile table. Dropped in the Dec 10 roadmap
  sweep (see `docs/PROJECT_HISTORY.md`).
- **`public.agent_params`** — `id uuid PK`, `action_name text`,
  `a_matrix jsonb`, `b_vector jsonb`, `created_at`, `last_updated`,
  `student_id text DEFAULT 'pretrained_policy'`, with a unique constraint
  on `(student_id, action_name)`. Actually held 5 rows (not 0 as first
  believed — all under a single shared `student_id = 'pretrained_policy'`,
  dated 2026-08-29, predating the real per-student LinUCB system). RLS on
  with a single policy `"Enable read/write for all"` (`ALL`, `qual: true`,
  `with_check: true`) — world-readable and world-writable, no auth check
  at all, including by the public anon key. Confirmed via grep this is
  still unreferenced anywhere in the codebase, confirmed the real
  per-student bandit state lives in `agent_state` instead, got the owner's
  explicit go-ahead ("drop it if it is of no use"), and dropped it via a
  direct migration on 2026-12-12 (`DROP TABLE IF EXISTS public.agent_params;`
  — see `docs/PROJECT_HISTORY.md`'s "Dec 12" entry for the full writeup).

## Data-only scripts (not schema, listed for completeness)

These are Python scripts under `backend/scripts/` that changed *rows*, not
table shape, directly against production with the owner's sign-off. They
are already narrated in detail in `docs/PROJECT_HISTORY.md` Part 3 and are
not re-described here:

- `fix_meta_starter_mismatch.py` — Dec 9, regenerated `starter_code`/`_meta`
  for all 473 problem rows.
- `fix_design_pattern_problems.py` — Dec 9, fixed 6 design-pattern problem
  rows' grading shape.
- `qa_full_catalog.py` / `qa_resume_catalog.py` — Dec 10, read-only QA
  (submitted every problem's own starter stub); no schema or row changes.

## How to apply this to a fresh environment (e.g. the dev project F-22 recommends)

1. Create a new, empty Supabase project.
2. Run `backend/schema.sql` top to bottom (it is not idempotent by design —
   run it once, against an empty database only).
3. Seed `bkt_params` with the 12 concept rows (values are in
   `docs/PROJECT_HISTORY.md` Part 4, "Bayesian Knowledge Tracing", or ask
   the owner for a fresh export — this ledger intentionally does not
   duplicate seed values that can drift from schema.sql).
4. Load the problem bank (473 rows) — there is currently no committed
   export/seed file for this; it would need a `pg_dump --data-only -t
   problems` from production or equivalent. Flagging this as a gap: F-23's
   backup mechanism (see `docs/roadmap/RUNBOOKS.md`) would also serve as
   this seed source once it exists.
5. Point `SUPABASE_URL`/`SUPABASE_KEY`/`SUPABASE_DB_URL` at the new project
   in a local `backend/.env` (never commit it).
