from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request, Response
from pydantic import BaseModel
from typing import Optional, List, Dict, Any
import httpx
import json
import hashlib
import random
import numpy as np

from app.core.config import settings
from app.core.database import get_supabase_admin, get_supabase_user, new_supabase_admin, run_db, fetch_all_rows
from app.core.dependencies import get_current_user, CurrentUser
from app.services.bkt import compute_effective_weight, update_mastery, get_bkt_params
from app.services.linucb import LinUCBAgent, get_unlocked_concepts, get_weakest_unlocked, PREREQUISITE_GRAPH, MASTERY_THRESHOLD
from app.services.gemini import generate_explanation
from app.services.piston import run_test_cases
from app.services.submit_quota import check_submit_quota
from app.services.bandit_state import claim_bandit_decision, log_bandit_decision, update_agent_state_atomic
from app.core.rate_limit import limiter

router = APIRouter(prefix="/api", tags=["core"])

from pydantic import BaseModel, Field

# Request Models

from pydantic import BaseModel

class StartRequest(BaseModel):
    problem_id: str

@router.post("/start")
async def start_problem(req: StartRequest, user: CurrentUser = Depends(get_current_user)):
    user_id = user.user_id
    import time
    # F-03/F-04: active_problem_state write — authenticated no longer has
    # INSERT/UPDATE on this table (2026_12_10_lock_down_student_writes.sql),
    # so this has to go through the service_role client. Reset the
    # server-derived attempt/compile counters (F-01) for a fresh attempt.
    admin = new_supabase_admin()
    pid = await _resolve_problem_id(req.problem_id)
    await run_db(admin.table("active_problem_state").upsert({
        "student_id": user_id,
        "problem_id": pid,
        "start_time": time.time(),
        "hint_used": False,
        "attempt_count": 0,
        "compile_error_count": 0,
    }, on_conflict="student_id,problem_id").execute)
    return {"status": "success"}

class HintRevealRequest(BaseModel):
    problem_id: str
    tier: str

@router.post("/hints/reveal")
@limiter.limit("60/minute")
async def reveal_hint(request: Request, req: HintRevealRequest, user: CurrentUser = Depends(get_current_user)):
    """Server-side record that a hint was actually revealed for this attempt.

    F-01: HintsPanel.tsx used to be purely client-side state — nothing told
    the backend a hint was used, so hint_used always arrived at /api/submit
    as its pydantic default (False), silently zeroing out LAMBDA_H in
    compute_effective_weight() and the hint-rate LinUCB feature. This is the
    minimal backend record of "a hint was revealed for this attempt";
    /api/submit reads it back from active_problem_state instead of trusting
    a client-supplied hint_used flag.
    """
    user_id = user.user_id
    pid = await _resolve_problem_id(req.problem_id)
    admin = new_supabase_admin()
    updated = await run_db(
        admin.table("active_problem_state")
        .update({"hint_used": True})
        .eq("student_id", user_id)
        .eq("problem_id", pid)
        .execute
    )
    if not updated.data:
        # Student revealed a hint without ever calling /api/start for this
        # problem (shouldn't normally happen, but don't lose the signal).
        import time as _t
        await run_db(admin.table("active_problem_state").upsert({
            "student_id": user_id,
            "problem_id": pid,
            "start_time": _t.time(),
            "hint_used": True,
        }, on_conflict="student_id,problem_id").execute)
    return {"status": "recorded"}

class SubmitRequest(BaseModel):
    problem_id: str
    code: str = Field(..., max_length=50000)
    language: str = "python"
    compile_error_count: int = 0
    time_on_task_seconds: float = 0
    hint_used: bool = False
    hint_used_at_attempt: Optional[int] = None
    attempt_count: int = 1

class SubmitResponse(BaseModel):
    verdict: str
    test_cases_passed: int
    test_cases_total: int
    mastery: dict
    # How much the mastery for THIS problem's concept changed. Positive on
    # accepted / partial-credit, zero on wrong_answer with no reward. The
    # frontend needs this to show "Mastery went up by X.X pts" accurately;
    # otherwise the UI shows a hard-coded 0.0.
    mastery_delta: float = 0.0
    next_problem: dict
    effective_weight: float
    explanation_status: str
    event_id: Optional[str] = None

class AbandonRequest(BaseModel):
    problem_id: str
    compile_error_count: int = 0
    time_on_task_seconds: float = 0
    attempt_count: int = 0
    hint_used: bool = False

import uuid as _uuid
import re as _re
import time as _time

# slug → uuid cache. The real problem bank was seeded with RANDOM uuids (not
# the uuid5(DNS, 'adaptcode.problem.<slug>') the resolver previously assumed),
# so slug→id must come from a title lookup in the problems table. Cache with a
# TTL to avoid a full-table scan per detail-page load.
_SLUG_CACHE: dict = {"map": {}, "built_at": 0.0}
_SLUG_TTL = 300  # seconds

def _slugify(s: str) -> str:
    s = (s or "").strip().lower()
    s = _re.sub(r"[^a-z0-9]+", "-", s)
    return s.strip("-")

async def _build_slug_map() -> dict:
    """Pull every problem's (problem_id, title) once and build a slug→id map.

    Ordered by created_at so that if a duplicate-titled row ever reappears
    (the Dec 9 2026 dedup cleaned up 486 such rows — see
    docs/PROJECT_HISTORY.md), resolution is at least deterministic (oldest
    row wins) instead of depending on Postgres's unordered scan order.
    """
    admin = get_supabase_admin()
    try:
        res = await run_db(admin.table("problems").select("problem_id,title").order("created_at").execute)
        rows = res.data or []
    except Exception:
        return {}
    m: dict = {}
    for r in rows:
        slug = _slugify(r.get("title") or "")
        if slug and slug not in m:
            m[slug] = r["problem_id"]
    return m

async def _resolve_problem_id(problem_id_or_slug: str) -> str:
    """Return the DB uuid for a problem given either its uuid (passthrough)
    or its slug (lookup by slugified title, cached). Falls back to uuid5 for
    any legacy explicitly-seeded slugs the lookup misses."""
    if not problem_id_or_slug:
        return problem_id_or_slug
    try:
        _uuid.UUID(problem_id_or_slug)
        return problem_id_or_slug
    except Exception:
        slug = _slugify(problem_id_or_slug)
        now = _time.time()
        if now - _SLUG_CACHE["built_at"] > _SLUG_TTL or not _SLUG_CACHE["map"]:
            _SLUG_CACHE["map"] = await _build_slug_map()
            _SLUG_CACHE["built_at"] = now
        hit = _SLUG_CACHE["map"].get(slug)
        if hit:
            return hit
        # Legacy fallback for a slug that was explicitly seeded via the old
        # uuid5 convention (preserves backwards compat with any client that
        # references such a problem).
        return str(_uuid.uuid5(_uuid.NAMESPACE_DNS, f"adaptcode.problem.{slug}"))


async def get_problem(jwt: str, problem_id: str, client: Optional[Any] = None):
    # F-20: `problems` RLS now has no public SELECT policy (see
    # 2026_12_12_lock_down_problems_select.sql) — the Dec 9 "readable by
    # anyone" policy let any anon/authenticated key pull solution_code and
    # hidden test_cases straight off PostgREST, bypassing _strip_answer_fields()
    # entirely. This internal helper still needs the hidden fields (grading
    # needs test_cases, the leak-guard needs solution_code) so it reads via
    # the service_role client instead of the no-longer-sufficient user JWT.
    #
    # F-12's per-request client reuse passes its *user-JWT* client here as
    # `client=` (same variable it reuses for get_mastery_vector/
    # get_recent_events, which still allow user-JWT reads) — but that client
    # has no SELECT access to `problems` at all post-F-20, so unlike
    # get_unsolved_problem()/get_mastery_vector()'s `client or ...` pattern,
    # a passed-in client here is NOT reused for the `problems` read itself;
    # only a fresh/explicit admin client would be valid for that, and
    # callers should pass their already-built `admin` (new_supabase_admin()),
    # not their per-request user-JWT `supabase`, if they want to avoid
    # constructing a second admin client — see submit_code()/abandon_problem()
    # below for the corrected call sites.
    pid = await _resolve_problem_id(problem_id)
    admin = client if client is not None else new_supabase_admin()
    res = await run_db(admin.table("problems").select("*").eq("problem_id", pid).execute)
    if not res.data:
        raise HTTPException(status_code=404, detail="Problem not found")
    return res.data[0]

async def get_mastery_vector(jwt: str, user_id: str, client: Optional[Any] = None):
    supabase = client or get_supabase_user(jwt)
    res = await run_db(supabase.table("mastery_scores").select("concept_tag, mastery_probability").eq("student_id", user_id).execute)
    return {row["concept_tag"]: float(row["mastery_probability"]) for row in res.data} if res.data else {}

async def get_recent_events(jwt: str, user_id: str, limit: int = 5, client: Optional[Any] = None):
    supabase = client or get_supabase_user(jwt)
    res = await run_db(supabase.table("session_events").select("*").eq("student_id", user_id).order("timestamp", desc=True).limit(limit).execute)
    return res.data or []

_PROBLEM_PICK_COLUMNS = "problem_id,title,concept_tag,difficulty_level"

def _stable_shuffled(items: list, seed_key: str) -> list:
    """Shuffle `items` deterministically from `seed_key`.

    F-09: `get_unsolved_problem` used to return `unsolved[0]` — the first row
    in whatever order PostgREST happened to return, so every student solving
    a given concept/difficulty bucket got the exact same problem sequence in
    lockstep. A per-(student, bucket) seed instead gives each student their
    own fixed ordering of that bucket — stable across repeated calls (so a
    page refresh or retry doesn't shuffle the in-progress pick out from under
    them) but different between students, which is the minimum fix the audit
    asked for (least-recently-shown would need tracking a last-shown
    timestamp per problem, a bigger schema change left for later).
    """
    if len(items) <= 1:
        return list(items)
    seed = int(hashlib.sha256(seed_key.encode()).hexdigest(), 16)
    shuffled = list(items)
    random.Random(seed).shuffle(shuffled)
    return shuffled

async def get_unsolved_problem(jwt: str, user_id: str, concept: str, difficulty: str, client: Optional[Any] = None):
    # F-20: problems is service_role-only now (no public SELECT policy) —
    # see get_problem() above. The session_events lookup below is already
    # explicitly scoped to this user_id in the query itself, so reading it
    # via the service_role client doesn't widen what this function can see.
    # Unlike get_mastery_vector()/get_recent_events() (F-12's `client or
    # get_supabase_user(jwt)` pattern), a passed-in `client` here still has
    # to be service_role-capable — the user-JWT client has no SELECT access
    # to `problems` at all post-F-20 — so there's no user-JWT fallback to
    # reuse; default to a fresh admin client when the caller passes none.
    supabase = client or new_supabase_admin()
    # Select only the columns this function actually uses (F-09) — the old
    # `select("*")` pulled every unsolved row's full test_cases/starter_code/
    # solution payload for the whole bucket just to read four fields off one
    # of them. Combined with the F-20 admin-client switch above, this also
    # means even a bug that accidentally returned one of these rows raw
    # couldn't leak solution_code/hidden test_cases — they were never
    # selected in the first place.
    prob_res = await run_db(supabase.table("problems").select(_PROBLEM_PICK_COLUMNS).eq("concept_tag", concept).eq("difficulty_level", difficulty).execute)
    problems = prob_res.data or []

    if not problems:
        # Fallback to any difficulty for this concept
        prob_res = await run_db(supabase.table("problems").select(_PROBLEM_PICK_COLUMNS).eq("concept_tag", concept).execute)
        problems = prob_res.data or []
        if not problems:
            # Absolute fallback
            prob_res = await run_db(supabase.table("problems").select(_PROBLEM_PICK_COLUMNS).limit(1).execute)
            problems = prob_res.data or []
            if not problems:
                return {}

    # Try to find one not solved by user
    solved_res = await run_db(supabase.table("session_events").select("problem_id").eq("student_id", user_id).eq("final_verdict", "Accepted").execute)
    solved_ids = {row["problem_id"] for row in (solved_res.data or [])}

    unsolved = [p for p in problems if str(p["problem_id"]) not in solved_ids]
    pool = unsolved if unsolved else problems
    selected = _stable_shuffled(pool, f"{user_id}:{concept}:{difficulty}")[0]

    return {
        "id": selected["problem_id"],
        "title": selected["title"],
        "concept": selected["concept_tag"],
        "difficulty": selected["difficulty_level"]
    }

async def select_next_problem(jwt: str, action: str, current_concept: str, current_difficulty: str, mastery_vector: dict, user_id: str, client: Optional[Any] = None):
    difficulty_order = ["easy", "medium", "hard"]
    try:
        current_idx = difficulty_order.index(current_difficulty)
    except ValueError:
        current_idx = 0
        
    target_difficulty = current_difficulty
    target_concept = current_concept
    
    if action == "easier_problem":
        target_difficulty = difficulty_order[max(0, current_idx - 1)]
    elif action == "harder_problem":
        target_difficulty = difficulty_order[min(2, current_idx + 1)]
    elif action == "redirect_prerequisite":
        prereqs = PREREQUISITE_GRAPH.get(current_concept, [])
        unmastered_prereqs = [p for p in prereqs if mastery_vector.get(p, 0) < MASTERY_THRESHOLD]
        if unmastered_prereqs:
            target_concept = min(unmastered_prereqs, key=lambda p: mastery_vector.get(p, 0))
        else:
            target_concept = get_weakest_unlocked(mastery_vector)
        target_difficulty = "medium"
    elif action == "hint_augmented":
        pass
    
    unlocked = get_unlocked_concepts(mastery_vector)
    if target_concept not in unlocked:
        target_concept = get_weakest_unlocked(mastery_vector)
        
    selected = await get_unsolved_problem(jwt, user_id, target_concept, target_difficulty, client=client)
    if action == "hint_augmented" and selected:
        selected["hint_pre_expanded"] = True
    return selected

@router.post("/submit", response_model=SubmitResponse)
@limiter.limit("20/minute")
async def submit_code(
    request: Request,
    response: Response,
    req: SubmitRequest,
    background_tasks: BackgroundTasks,
    user: CurrentUser = Depends(get_current_user),
):
    user_id = getattr(user, "user_id", str(user))
    user_jwt = getattr(user, "jwt", "")

    # Only Python and Java are offered to students (2026-12-10): JavaScript
    # and C++ were dropped to cut load on the single-EC2-instance Piston
    # sandbox, which was already seen saturating under submission bursts
    # (see docs/PROJECT_HISTORY.md "Dec 9 (night)"/the dedup QA pass).
    if req.language not in ("python", "java"):
        raise HTTPException(status_code=400, detail=f"Unsupported language: {req.language}")

    # Enforce daily submit quota (Requirement R2). check_submit_quota() can
    # take the psycopg2 direct-Postgres path (F-12: a real blocking socket
    # call), so it always goes through run_db(), never inline on the loop.
    quota = await run_db(check_submit_quota, user_id)
    if not quota.allowed:
        raise HTTPException(
            status_code=429,
            detail=f"Daily submit limit reached ({quota.current_count}/{quota.cap}). Resets at {quota.resets_at}.",
            headers={"X-AdaptCode-Submits-Today": str(quota.current_count)},
        )

    # Attach current submit count header on allowed submission
    response.headers["X-AdaptCode-Submits-Today"] = str(quota.current_count + 1)

    # Frontend may send a slug ("two-sum"); every downstream column is uuid-typed,
    # so normalize once at the top and reuse everywhere.
    problem_uuid = await _resolve_problem_id(req.problem_id)
    req.problem_id = problem_uuid
    # F-12: one user-JWT client built once per request and threaded through
    # get_problem/get_mastery_vector/get_recent_events below, instead of each
    # helper constructing (and auth'ing) its own client for the same jwt.
    supabase = get_supabase_user(user_jwt)
    # F-03/F-04: every write below this point goes through the service_role
    # client, never the user-JWT one — authenticated no longer has
    # INSERT/UPDATE on active_problem_state/mastery_scores/session_events/
    # agent_state/bandit_decisions (2026_12_10_lock_down_student_writes.sql).
    # new_supabase_admin() (not the shared get_supabase_admin() singleton) so
    # this doesn't drift off service_role if something earlier in the
    # process signed a user in on the shared client.
    admin = new_supabase_admin()
    # get_problem() reads `problems`, which post-F-20 only the service_role
    # client can read — pass `admin`, not the per-request user-JWT
    # `supabase`, even though the latter is what F-12 built for reuse here.
    problem = await get_problem(user_jwt, problem_uuid, client=admin)
    user_mastery = await get_mastery_vector(user_jwt, user_id, client=supabase)
    recent_events = await get_recent_events(user_jwt, user_id, limit=5, client=supabase)

    # F-01/F-02: derive attempt_count / compile_error_count / hint_used
    # server-side from active_problem_state instead of trusting
    # req.hint_used / req.attempt_count / req.compile_error_count. The
    # frontend's SubmitRequest never actually sends these (they always sit
    # at their pydantic defaults), and even if it did, a client-supplied
    # value is trivially gameable (always send attempt_count=1).
    import time
    aps_res = await run_db(
        admin.table("active_problem_state")
        .select("start_time, hint_used, attempt_count, compile_error_count")
        .eq("student_id", user_id).eq("problem_id", req.problem_id)
        .execute
    )
    aps_row = aps_res.data[0] if aps_res.data else None

    server_time = int(req.time_on_task_seconds)
    if aps_row:
        server_time = int(time.time() - float(aps_row["start_time"]))
        if server_time < 0: server_time = 1
        if server_time > 3600: server_time = 3600

    attempt_count_server = (aps_row.get("attempt_count", 0) if aps_row else 0) + 1
    compile_error_count_prior = aps_row.get("compile_error_count", 0) if aps_row else 0
    hint_used_server = bool(aps_row.get("hint_used")) if aps_row else False

    # 1. Execute via Piston (harness wraps function-style code for function-based problems)
    test_cases = problem.get("test_cases", [])
    starter = problem.get("starter_code") or {}
    function_meta = starter.get("_meta") if isinstance(starter, dict) else None
    execution = await run_test_cases(req.code, req.language, test_cases, function_meta=function_meta)

    compile_error_count_server = compile_error_count_prior + (1 if execution["verdict"] == "compile_error" else 0)

    # 2. Compute effective correctness
    result_binary = 1 if execution["verdict"] == "accepted" else 0
    difficulty_level = problem.get("difficulty_level", "medium")

    # F-05: an already-Accepted problem gives no further BKT evidence.
    # Without this, resubmitting the same (or trivially modified) accepted
    # code is free extra "correct" evidence toward mastery, and reaching the
    # mastery threshold in two lucky submissions is exactly the gameability
    # this closes; the submission itself still grades normally (real test
    # results, real "Accepted" verdict) — only its weight toward mastery is
    # zeroed.
    already_solved = False
    if execution["verdict"] == "accepted":
        prior_accepted = await run_db(
            supabase.table("session_events").select("event_id")
            .eq("student_id", user_id).eq("problem_id", req.problem_id)
            .eq("final_verdict", "Accepted").limit(1).execute
        )
        already_solved = bool(prior_accepted.data)

    w = compute_effective_weight(
        result=result_binary,
        hint_used=hint_used_server,
        attempt_count=attempt_count_server,
        compile_errors=compile_error_count_server,
        time_seconds=server_time,
        difficulty=difficulty_level,
    )
    if already_solved:
        w = 0.0

    # 3. Update BKT mastery
    # already_solved means "no additional evidence either way" — pass None
    # (true no-op), not w's 0.0 (which update_mastery() correctly treats as
    # real evidence of an incorrect answer and would wrongly lower mastery;
    # see update_mastery()'s docstring). `w` itself still reports 0.0 in the
    # API response/effective_weight so clients can see no evidence was fed.
    concept = problem["concept_tag"]
    bkt_params = await run_db(get_bkt_params, concept)
    concept_L0 = bkt_params[0] if isinstance(bkt_params, tuple) else bkt_params.get("L0", 0.3)
    old_mastery = user_mastery.get(concept, concept_L0)
    new_mastery = update_mastery(old_mastery, None if already_solved else w, concept)
    user_mastery[concept] = new_mastery

    # 4. Persist the server-derived attempt counters, delete the in-progress
    # row once the problem is solved/abandoned so a future re-attempt starts
    # fresh evidence-wise.
    if execution["verdict"] == "accepted":
        await run_db(admin.table("active_problem_state").delete().eq("student_id", user_id).eq("problem_id", req.problem_id).execute)
    else:
        await run_db(admin.table("active_problem_state").upsert({
            "student_id": user_id,
            "problem_id": req.problem_id,
            "start_time": aps_row["start_time"] if aps_row else time.time(),
            "hint_used": hint_used_server,
            "attempt_count": attempt_count_server,
            "compile_error_count": compile_error_count_server,
        }, on_conflict="student_id,problem_id").execute)

    # 5. Atomically record mastery + session + session_events (F-11): one
    # Postgres function call instead of four separate round trips, so a
    # crash between any two of them can't leave the student's progress
    # inconsistent (see 2026_12_10_record_submission_rpc.sql for why the
    # LinUCB write below stays separate).
    VERDICT_MAP = {
        "accepted": "Accepted",
        "wrong_answer": "Wrong Answer",
        "compile_error": "Compilation Error",
        "runtime_error": "Runtime Error",
        "time_limit_exceeded": "Time Limit Exceeded",
        "abandoned": "Abandoned"
    }
    mapped_verdict = VERDICT_MAP.get(execution["verdict"], "Abandoned")

    rpc_res = await run_db(admin.rpc("record_submission", {
        "p_student_id": user_id,
        "p_concept_tag": concept,
        "p_mastery_probability": new_mastery,
        "p_problem_id": req.problem_id,
        "p_difficulty_level": difficulty_level,
        "p_compile_errors": compile_error_count_server,
        "p_time_on_task_seconds": server_time,
        "p_hint_used": hint_used_server,
        "p_attempt_count": attempt_count_server,
        "p_final_verdict": mapped_verdict,
        "p_reward_signal": w,
        "p_abandoned": False,
    }).execute)
    rpc_row = rpc_res.data[0] if rpc_res.data else {}
    event_id = rpc_row.get("event_id")

    # 6. LinUCB — per-student state (F-07), reward attributed to the decision
    # that actually routed the student to THIS problem (F-06/F-08), not to
    # whatever action is about to be picked for the next one.
    curr_diff = difficulty_level
    consecutive_same_diff = 0
    for event in recent_events:
        if event.get("difficulty_level") == curr_diff:
            consecutive_same_diff += 1
        else:
            break

    claimed = await run_db(claim_bandit_decision, admin, user_id, req.problem_id)
    if claimed:
        prior_action_idx = int(claimed["action_idx"])
        prior_context = np.array(claimed["context"], dtype=float)
        reward_calc_agent = LinUCBAgent(d=16, alpha=1.0)  # compute_reward is pure; no state needed
        reward = reward_calc_agent.compute_reward(
            verdict=execution["verdict"],
            hint_used=hint_used_server,
            w=w,
            prev_difficulty=recent_events[0].get("difficulty_level", "medium") if recent_events else "medium",
            curr_difficulty=curr_diff,
            consecutive_same_diff=consecutive_same_diff,
        )

        def _mutate(db_row):
            a = LinUCBAgent(d=16, alpha=1.0)
            a.load_state(db_row or {})
            a.update(prior_action_idx, prior_context, reward)
            return (
                {str(k): v.tolist() for k, v in a.A.items()},
                {str(k): v.tolist() for k, v in a.b.items()},
            )

        await run_db(update_agent_state_atomic, admin, user_id, _mutate)
    # else: no pending decision for this problem (direct navigation, or a
    # concurrent duplicate submit already claimed it) — skip bandit
    # training for this submission; grading/mastery above are unaffected.

    # Pick (and log) the decision that will route the student to their next
    # problem, using this student's current (possibly just-updated) state.
    agent_res = await run_db(admin.table("agent_state").select("*").eq("student_id", user_id).execute)
    agent = LinUCBAgent(d=16, alpha=1.0)
    agent.load_state(agent_res.data[0] if agent_res.data else {})

    x = agent.build_context(user_mastery, recent_events)
    allowed = agent.get_allowed_actions(user_mastery, concept)
    action_idx = agent.select_action(x, allowed)

    # FR-5: Diagnostic Escalation Thresholds — now on server-derived counters.
    if attempt_count_server >= 3 or compile_error_count_server >= 5 or server_time > 1200:
        if 3 in allowed:
            action_idx = 3

    next_prob = await select_next_problem(
        jwt=user.jwt,
        action=agent.ACTIONS[action_idx],
        current_concept=concept,
        current_difficulty=problem.get("difficulty_level", "medium"),
        mastery_vector=user_mastery,
        user_id=user_id,
        # select_next_problem() threads this straight into
        # get_unsolved_problem(), which reads `problems` — post-F-20 that
        # needs the service_role client, not the per-request user-JWT
        # `supabase` (same fix as get_problem() above).
        client=admin,
    )
    if next_prob and next_prob.get("id"):
        # Log the decision that produced next_prob so that when the student
        # submits IT, the reward for that outcome gets attributed to
        # action_idx/x exactly as they are right now — not recomputed later.
        await run_db(log_bandit_decision, admin, user_id, next_prob["id"], action_idx, x)

    # 7. Explanation
    explanation_status = "not_needed"
    if execution["verdict"] != "accepted" and event_id:
        explanation_status = "pending"
        background_tasks.add_task(
            generate_explanation,
            session_event_id=event_id,
            user_id=user_id,
            code=req.code,
            error_output=execution.get("error_output", ""),
            concept=concept,
            verdict=execution["verdict"]
        )
        
    return SubmitResponse(
        verdict=execution["verdict"],
        test_cases_passed=execution["passed"],
        test_cases_total=execution["total"],
        mastery=user_mastery,
        mastery_delta=float(new_mastery - old_mastery),
        next_problem=next_prob,
        effective_weight=w,
        explanation_status=explanation_status,
        event_id=event_id
    )

@router.post("/abandon")
async def abandon_problem(req: AbandonRequest, user: CurrentUser = Depends(get_current_user)):
    user_id = user.user_id
    req.problem_id = await _resolve_problem_id(req.problem_id)
    # F-03/F-04: mastery_scores/session_events/active_problem_state writes —
    # service_role only, same reasoning as submit_code above.
    admin = new_supabase_admin()
    # F-12: one user-JWT client, reused by both helper calls below.
    supabase = get_supabase_user(user.jwt)
    # Same F-20 client-type fix as submit_code() above: get_problem() needs
    # the service_role client, not the per-request user-JWT one.
    problem = await get_problem(user.jwt, req.problem_id, client=admin)
    concept = problem["concept_tag"]
    user_mastery = await get_mastery_vector(user.jwt, user_id, client=supabase)

    # F-01/F-02 (closed here 2026-12-10 — flagged as a known gap when the
    # submit_code() path was fixed): derive these server-side from
    # active_problem_state instead of trusting req.hint_used /
    # req.attempt_count / req.compile_error_count, same reasoning and same
    # source as submit_code() above. Can't raise mastery either way
    # (reward_signal is always 0 for an abandon), but a trusted record of
    # how a student actually struggled before giving up still matters for
    # anything that later reads session_events (analytics, a future model
    # fit) — it shouldn't be whatever number the client felt like sending.
    import time
    aps_res = await run_db(
        admin.table("active_problem_state")
        .select("start_time, hint_used, attempt_count, compile_error_count")
        .eq("student_id", user_id).eq("problem_id", req.problem_id)
        .execute
    )
    aps_row = aps_res.data[0] if aps_res.data else None

    server_time = int(req.time_on_task_seconds)
    if aps_row:
        server_time = int(time.time() - float(aps_row["start_time"]))
        if server_time < 0: server_time = 1
        if server_time > 3600: server_time = 3600

    attempt_count_server = aps_row.get("attempt_count", 0) if aps_row else 0
    compile_error_count_server = aps_row.get("compile_error_count", 0) if aps_row else 0
    hint_used_server = bool(aps_row.get("hint_used")) if aps_row else False

    bkt_params = await run_db(get_bkt_params, concept)
    concept_L0 = bkt_params[0] if isinstance(bkt_params, tuple) else bkt_params.get("L0", 0.3)
    old_mastery = user_mastery.get(concept, concept_L0)
    # Abandoning is not evidence of an incorrect answer — None is a true
    # no-op (see update_mastery()'s docstring); w=0.0 would wrongly lower
    # mastery as if this were a submitted wrong answer.
    new_mastery = update_mastery(old_mastery, None, concept)

    await run_db(admin.rpc("record_submission", {
        "p_student_id": user_id,
        "p_concept_tag": concept,
        "p_mastery_probability": new_mastery,
        "p_problem_id": req.problem_id,
        "p_difficulty_level": problem.get("difficulty_level", "medium"),
        "p_compile_errors": compile_error_count_server,
        "p_time_on_task_seconds": server_time,
        "p_hint_used": hint_used_server,
        "p_attempt_count": attempt_count_server,
        "p_final_verdict": "Abandoned",
        "p_reward_signal": 0.0,
        "p_abandoned": True,
    }).execute)

    await run_db(admin.table("active_problem_state").delete().eq("student_id", user_id).eq("problem_id", req.problem_id).execute)

    return {"status": "recorded"}

@router.get("/explanation/{event_id}")
async def get_explanation_status(event_id: str, user: CurrentUser = Depends(get_current_user)):
    user_id = user.user_id
    try:
        _uuid.UUID(event_id)
    except ValueError:
        # Not a real event_id (e.g. the frontend's offline-fallback path uses
        # a client-side Date.now() timestamp as a placeholder id when the real
        # /api/submit call failed) — a malformed id crashed this with an
        # unhandled "invalid input syntax for type uuid" 500 (found 2026-12-09
        # while investigating why this endpoint's polling loop filled Cloud
        # Run logs with 500s). Report "pending" instead of raising, same as
        # the real-but-not-yet-written-row case below.
        return {"status": "pending"}
    supabase = get_supabase_user(user.jwt)
    res = await run_db(supabase.table("explanations").select("*").eq("session_event_id", event_id).execute)
    if not res.data:
        return {"status": "pending"}
    
    explanation = res.data[0]
    return {
        "status": explanation["status"],
        "what_went_wrong": explanation.get("what_went_wrong"),
        "why_approach_fails": explanation.get("why_approach_fails"),
        "concept_to_review": explanation.get("concept_to_review"),
    }



@router.get("/next-problem")
async def get_next_problem_endpoint(easier: bool = False, user: CurrentUser = Depends(get_current_user)):
    """Pick the student's next problem.

    `easier=true` is the Today page's "Give me something easier" button.
    Until 2026-12-23 that button went to the exact same endpoint as "Start
    practising" with no flag at all, so it could (and in a live test did)
    hand back a Medium problem straight after an Easy one. When the student
    explicitly asks for easier, honour it by forcing the bandit's own
    "easier_problem" action instead of letting LinUCB pick; the decision is
    still logged below so reward attribution stays correct.
    """
    user_id = user.user_id
    mastery = await get_mastery_vector(user.jwt, user_id)
    recent_events = await get_recent_events(user.jwt, user_id, limit=5)
    weakest = get_weakest_unlocked(mastery)
    
    agent = LinUCBAgent(d=16, alpha=1.0)
    # F-07: per-student state — fresh service_role client, same rationale as
    # submit_code (new_supabase_admin(), not the shared singleton, so this
    # can't drift off service_role on a login elsewhere in the process).
    admin = new_supabase_admin()
    res = await run_db(admin.table("agent_state").select("*").eq("student_id", user_id).execute)
    db_row = res.data[0] if res.data else {}
    agent.load_state(db_row)

    x = agent.build_context(mastery, recent_events)
    allowed = agent.get_allowed_actions(mastery, weakest)

    action = agent.select_action(x, allowed)
    if easier:
        action = agent.ACTIONS.index("easier_problem")

    next_problem = await select_next_problem(
        jwt=user.jwt,
        action=agent.ACTIONS[action],
        current_concept=weakest,
        current_difficulty="medium",
        mastery_vector=mastery,
        user_id=user_id,
        # Reuse the admin client already built above instead of
        # get_unsolved_problem() constructing its own (F-12 intent; also
        # correct per F-20 — problems needs service_role, not user-JWT).
        client=admin,
    )
    if next_problem and next_problem.get("id"):
        # F-06/F-08: log this decision too, so a submission for the problem
        # this returns still gets correct reward attribution even if the
        # student reached it via GET /api/next-problem rather than /api/submit.
        await run_db(log_bandit_decision, admin, user_id, next_problem["id"], action, x)
    return next_problem

def _strip_answer_fields(problem: dict) -> dict:
    """Remove hidden test cases and every answer-revealing field before a
    problem row leaves the server. Every endpoint that returns a problem to a
    student must route through this — found 2026-12-10 that /api/diagnostic
    and /api/problems/{id} were returning solution_code and hidden test
    cases unfiltered (select("*")), letting any signed-in user read the
    answer. solution_explanation (prose walkthrough of the solution, same
    leak class as solution_code) was found missing from this list while
    fixing F-19/F-20 and added the same way."""
    problem = dict(problem)
    problem.pop("solution_code", None)
    problem.pop("solution_explanation", None)
    tcs = problem.get("test_cases")
    if isinstance(tcs, list):
        problem["test_cases"] = [tc for tc in tcs if not (isinstance(tc, dict) and tc.get("is_hidden"))]
    return problem

@router.get("/diagnostic")
async def run_diagnostic(user: CurrentUser = Depends(get_current_user)):
    user_id = user.user_id
    diagnostic_concepts = ["basic_syntax", "loops", "arrays", "strings", "hashing"]
    problems = []
    # F-19/F-20: this used to read via the user-JWT client under a public
    # "problems readable by anyone" RLS policy (added 2026-12-09 for an
    # unrelated grading-404 fix) — that policy let the raw rows, including
    # solution_code and hidden test_cases, come back over PostgREST before
    # _strip_answer_fields() ever ran. The policy is now dropped (see
    # 2026_12_12_lock_down_problems_select.sql); reads go through the
    # service_role client and _strip_answer_fields() below is the only place
    # those fields get removed before the response leaves the server.
    admin = new_supabase_admin()

    for concept in diagnostic_concepts:
        res = await run_db(admin.table("problems").select("*").eq("concept_tag", concept).eq("difficulty_level", "easy").limit(2).execute)
        if res.data:
            problems.extend(_strip_answer_fields(p) for p in res.data)

    return {"diagnostic_problems": problems, "total": len(problems)}
@router.get("/problems")
async def get_all_problems():
    # Problems are public catalogue data — admin client, no per-user JWT needed.
    # The problems table itself is a fixed ~473-row catalogue (well under
    # PostgREST's 1000-row cap), so a single .execute() is fine here.
    supabase = get_supabase_admin()
    res = await run_db(supabase.table("problems").select("problem_id, title, difficulty_level, concept_tag").execute)

    # Pull aggregate acceptance alongside the catalogue so the frontend can
    # render real stats instead of a fake hash-derived number. Count DISTINCT
    # students per (problem, outcome) so a single student grinding 50 attempts
    # on one problem doesn't dominate the acceptance ratio for everyone.
    #
    # F-13: unlike problems, session_events is global and append-only across
    # every student's every submission — it already silently truncated past
    # PostgREST's 1000-row cap once real usage grew past a few dozen
    # submissions, understating acceptance for everyone. Page through it.
    events_data = await fetch_all_rows(
        lambda start, end: supabase.table("session_events")
            .select("problem_id, student_id, final_verdict")
            .range(start, end)
    )
    attempts: dict[str, set] = {}
    accepted: dict[str, set] = {}
    for e in events_data:
        pid = e.get("problem_id")
        sid = e.get("student_id")
        if not pid or not sid:
            continue
        attempts.setdefault(pid, set()).add(sid)
        if e.get("final_verdict") == "Accepted":
            accepted.setdefault(pid, set()).add(sid)

    # Dedupe by title — earlier seeder iterations left orphan rows with
    # concept-scoped UUIDs; the canonical slug-UUID row is the one students
    # actually land on via /problem/<slug>. Keep the first occurrence per title
    # so the list shows each problem exactly once.
    seen: set = set()
    data = []
    for p in (res.data or []):
        title = (p.get("title") or "").strip()
        if not title or title in seen:
            continue
        seen.add(title)
        pid = p["problem_id"]
        n_att = len(attempts.get(pid, ()))
        n_acc = len(accepted.get(pid, ()))
        data.append({
            "id": pid,
            "title": title,
            "difficulty_level": p["difficulty_level"],
            "concept_tag": p["concept_tag"],
            "attempts": n_att,
            "accepted": n_acc,
            "acceptance": round(n_acc / n_att, 3) if n_att > 0 else None,
        })
    return {"status": "success", "data": data}

@router.get("/problems/{problem_id}")
async def get_single_problem(problem_id: str, user: CurrentUser = Depends(get_current_user)):
    """Return a problem for the signed-in student.

    Hidden test cases are stripped before the response leaves the server — a
    student with the hidden inputs/outputs could trivially hard-code a
    stdin→stdout lookup and bypass the grader. Only visible example cases
    (used to describe the problem) are returned.
    """
    pid = await _resolve_problem_id(problem_id)
    supabase = get_supabase_admin()
    res = await run_db(supabase.table("problems").select("*").eq("problem_id", pid).execute)
    if not res.data:
        raise HTTPException(status_code=404, detail="Problem not found")
    problem = _strip_answer_fields(res.data[0])
    return {"status": "success", "problem": problem}
