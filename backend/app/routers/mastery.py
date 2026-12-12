from typing import Dict, Any
from fastapi import APIRouter, HTTPException, Depends
from app.core.database import get_supabase_admin, get_supabase_user, new_supabase_admin, run_db, fetch_all_rows
from app.core.dependencies import get_current_user, CurrentUser
from app.services.bkt import get_bkt_params
from app.services.prerequisites import can_access_concept, PREREQUISITE_GRAPH, MASTERY_THRESHOLD

router = APIRouter(prefix="/api", tags=["mastery"])

@router.get("/mastery")
async def get_mastery(user: CurrentUser = Depends(get_current_user)) -> Dict[str, Any]:
    user_id = user.user_id
    try:
        supabase = get_supabase_user(user.jwt)
        mastery_res = await run_db(supabase.table("mastery_scores").select("*").eq("student_id", user_id).execute)
        mastery_dict = {row['concept_tag']: float(row['mastery_probability']) for row in mastery_res.data}

        # F-13: a single student's session_events grows without bound over
        # their lifetime on the platform (every attempt, forever) — a plain
        # .execute() silently truncates at PostgREST's 1000-row cap once a
        # long-term student has made more than 1000 submissions, understating
        # their own attempted/solved counts below. Page through it.
        events = await fetch_all_rows(
            lambda start, end: supabase.table("session_events")
                .select("concept_tag, final_verdict")
                .eq("student_id", user_id)
                .range(start, end)
        )

        concepts = ['basic_syntax', 'loops', 'arrays', 'strings', 'hashing', 'two_pointers', 
                    'sliding_window', 'recursion', 'backtracking', 'binary_search', 'trees', 'dynamic_programming']
        
        result = []
        for c in concepts:
            c_events = [e for e in events if e['concept_tag'] == c]
            attempted = len(c_events)
            solved = len([e for e in c_events if e['final_verdict'] == 'Accepted'])
            
            prereqs = PREREQUISITE_GRAPH.get(c, [])
            
            bkt_params = await run_db(get_bkt_params, c)
            # get_bkt_params returns (L0, p_t, p_g, p_s); index 0 is L0.
            concept_L0 = bkt_params[0] if isinstance(bkt_params, tuple) else bkt_params.get("L0", 0.3)
            
            result.append({
                "concept_tag": c,
                "mastery_probability": mastery_dict.get(c, concept_L0),
                "is_unlocked": can_access_concept(c, mastery_dict),
                "prerequisites": prereqs,
                "problems_attempted": attempted,
                "problems_solved": solved
            })
            
        return {"status": "success", "data": result}
    except Exception as e:
        from app.core.logging import logger
        logger.error("operation failed", exc_info=True)
        raise HTTPException(status_code=500, detail="An internal error occurred.")

from pydantic import BaseModel

class OnboardingRequest(BaseModel):
    mastered_concepts: list[str]

@router.post("/onboarding/complete")
async def complete_onboarding(req: OnboardingRequest, user: CurrentUser = Depends(get_current_user)) -> Dict[str, Any]:
    user_id = user.user_id
    try:
        # F-03/F-04: this endpoint used to write mastery_probability=0.85
        # for ANY concept-tag string the client sent, with zero validation —
        # a signed-in student could set mastery_probability for a concept
        # that isn't one of the 12 real ones (junk row, no real effect) or,
        # worse, rely on the client-trusted write path at all. Validate
        # against the real concept tags and route the write through the
        # service_role client now that authenticated has no INSERT/UPDATE on
        # mastery_scores (2026_12_10_lock_down_student_writes.sql).
        valid_concepts = set(PREREQUISITE_GRAPH.keys())
        requested = set(req.mastered_concepts)
        unknown = requested - valid_concepts
        if unknown:
            raise HTTPException(status_code=400, detail=f"Unknown concept tag(s): {sorted(unknown)}")

        admin = new_supabase_admin()
        records = [
            {
                "student_id": user_id,
                "concept_tag": c,
                # Cap at MASTERY_THRESHOLD — onboarding self-report should
                # unlock downstream concepts, never exceed the value the
                # real BKT update path would ever consider "mastered".
                "mastery_probability": MASTERY_THRESHOLD,
            }
            for c in requested
        ]

        if records:
            await run_db(admin.table("mastery_scores").upsert(records, on_conflict="student_id,concept_tag").execute)

        return {"status": "success", "message": "Onboarding completed successfully"}
    except HTTPException:
        raise
    except Exception as e:
        from app.core.logging import logger
        logger.error("operation failed", exc_info=True)
        raise HTTPException(status_code=500, detail="An internal error occurred.")
