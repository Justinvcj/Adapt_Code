# AdaptCode System Architecture

**Last updated:** 2026-12-12 (rewritten from scratch; the previous version
dated 2026-09-23 described a `localhost:2000` Piston setup that was replaced
in November).

AdaptCode is an intelligent tutoring system that evaluates student code
submissions, tracks their knowledge probabilistically, and adaptively
recommends their next practice problem.

This document is a concise, current description of the deployed system. For
depth, see:
- [`CLAUDE.md`](../CLAUDE.md) — "Architecture" and "Current state" sections,
  kept rigorously up to date; treat it as the source of truth if anything here
  ever drifts.
- [`docs/PROJECT_HISTORY.md`](PROJECT_HISTORY.md) — the full narrative of
  every phase, pivot, bug, and fix, in order, at interview depth.
- [`docs/roadmap/ARCHITECTURE.md`](roadmap/ARCHITECTURE.md) — a deeper,
  dated (2026-11-16) as-built/target architecture writeup produced for the
  roadmap. Treat it as a historical snapshot, not current state: most of the
  gaps its "Part A" describes (no per-student bandit state, no atomic submit
  transaction, no real Run endpoint, no Piston back-pressure, a broken Java
  harness) were closed in the work PROJECT_HISTORY.md's "Dec 10 (roadmap
  sweep)" entry narrates.
- [`SECURITY.md`](../SECURITY.md) — the security posture and threat model.

---

## 1. High-level components

1. **Frontend — Next.js 14 (App Router), `frontend/`.** Deployed on Vercel.
   Renders the Monaco editor, the mastery/concept-graph UI, and the adaptive
   "next problem" flow. Falls back to static mock data
   (`frontend/src/data/problems.ts`) if `NEXT_PUBLIC_API_URL` is unset or the
   API 5xxs, so the UI never crashes offline.

2. **Backend ("Brain") — FastAPI, `backend/`.** Hosted on Google Cloud Run.
   Orchestrates authentication, telemetry storage, code execution, and the
   adaptive algorithms (BKT + LinUCB). Talks to Supabase via the official
   Python SDK (mixed user-JWT and service-role clients) and to the Piston
   sandbox over a Tailscale sidecar.

3. **Code sandbox — Piston, on a single AWS EC2 instance,** reached only over
   Tailscale VPN (no public port). Executes submitted Python/Java code in
   ephemeral, resource-capped runtimes. A bounded semaphore in
   `backend/app/services/piston.py` caps backend-side concurrency so a burst
   of submissions can't starve the single instance (this sandbox has a real,
   demonstrated capacity ceiling under synchronized bursts — see
   `docs/PROJECT_HISTORY.md`'s Dec 10 QA entries). JavaScript and C++ are
   accepted as stored starter-code/harness data but rejected server-side on
   `/api/submit` (400) to keep load on the single instance manageable; only
   Python and Java are offered in the submission language picker.

4. **Database + Auth — Supabase (Postgres + hybrid email/password and Google
   OAuth).** One project (`mnsuaqcrvnocvgbfreei`) serves both production and
   all prior development/testing — there is no separate dev project. Central
   state store for the problem catalogue (473 problems), session telemetry,
   mastery scores, and per-student bandit state.

---

## 2. The adaptive loop (submission pipeline)

Triggered whenever a student submits code via `/api/submit` in
`backend/app/routers/problems.py`. The pipeline runs as a single atomic
transaction via the `record_submission()` Postgres RPC (added in the Dec 10
roadmap sweep, closing an earlier gap where 4-5 independent HTTP writes could
leave mastery/telemetry/bandit state inconsistent on a mid-request crash).

### Phase 1 — Evaluation
1. The backend loads the problem's hidden test cases from `public.problems`.
2. It calls the Piston sandbox (`backend/app/services/piston.py`) once per
   test case, through the Tailscale-only EC2 host, behind the concurrency
   semaphore.
3. Piston returns stdout/stderr/exit code per case; the backend derives a
   verdict (`Accepted`, `Wrong Answer`, `Runtime Error`, `Compilation Error`).
4. A separate `/api/run` endpoint (added Dec 10) lets the frontend's "Run"
   button execute only the problem's *visible* test cases, without touching
   mastery/bandit state or counting against the submission cap.

### Phase 2 — Bayesian Knowledge Tracing (BKT) update
1. The backend computes a difficulty- and evidence-weighted update (see
   `backend/app/services/bkt.py`'s `update_mastery(prior, w)`), where `w` is
   real evidence strength, not a placeholder — `w=0.0` means "the student got
   it wrong" (lowers mastery), and `w=None` means "no evidence either way"
   (true no-op, used by resubmission/abandon paths after a Dec 10 bug fix).
2. The new mastery probability is written to `mastery_scores`.

### Phase 3 — Telemetry
1. The backend inserts a row into `session_events` with server-derived
   fields only (hint usage, attempt count, elapsed time, compile errors are
   computed server-side from `active_problem_state`, not trusted from the
   client — this closed a gaming vector where a client could claim "first
   try, no hints").

### Phase 4 — LinUCB contextual bandit (next-problem selection)
1. The backend loads the student's own personalized `A`/`b` matrices from
   `agent_state`, keyed per student (fixed Dec 10 — this used to be one
   shared global row for every student).
2. It builds a context vector from recent performance and current mastery,
   selects a pedagogical action (easier / same / harder / prerequisite
   redirect), and queries for a matching unsolved problem.
3. The reward used to update the bandit is attributed to the verdict of the
   problem the action actually produced, not a stale prior-problem signal.

### Phase 5 — LLM diagnostics (background task)
1. If the verdict is not `Accepted`, a FastAPI background task calls
   `backend/app/services/gemini.py`.
2. Gemini analyzes the code and failing test case, returning structured JSON
   (`what_went_wrong`, `why_approach_fails`, `concept_to_review`), stored in
   `explanations` and polled by the frontend via
   `/api/explanation/{event_id}`.

---

## 3. Database schema (summary)

| Table | Purpose | Notes |
|---|---|---|
| `users` | Auth/profile | `role`, `is_pro`, `display_name` |
| `problems` | The curriculum | 473 rows; `test_cases` and `starter_code` JSONB incl. `_meta` (function name, parameter types) |
| `sessions` | Grouped learning sessions | one long session per user in practice |
| `session_events` | Granular, server-derived telemetry | one row per submit/abandon |
| `mastery_scores` | BKT current state | unique `(student_id, concept_tag)` |
| `agent_state` | Per-student LinUCB matrices | one row per student (fixed Dec 10; was one shared row) |
| `active_problem_state` | Start time per (student, problem) | backs server-derived elapsed time |
| `explanations` | LLM tutoring output | unique per event |
| `bkt_params` | Per-concept BKT calibration | created/seeded Dec 9 (previously defined in `schema.sql` but never created live) |
| `login_attempts`, `audit_log`, `system_failures` | Security/ops | RLS enabled, backend writes via direct Postgres |

The authoritative schema is `backend/schema.sql`, kept in sync with the live
database and tracked by `backend/migrations/README.md`'s migration ledger
(added in the Dec 10 roadmap sweep, closing a prior gap where the live
database and the checked-in schema could silently diverge).

---

## 4. What's still open

See `docs/roadmap/AUDIT_FINDINGS.md` (git-ignored; not in this public repo's
tracked history) for the live-tracked backlog, and `docs/PROJECT_HISTORY.md`
for what has already been fixed. As of this writing, known open items include:
Tailscale auth-key expiry monitoring, GCP/AWS budget alerts, an unexercised
backup-restore workflow, and `agent_params`'s overly-open RLS policy pending
an owner decision on whether to drop it (see `CLAUDE.md`'s guardrails).
