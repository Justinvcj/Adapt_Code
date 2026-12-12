import hashlib
from datetime import datetime
from typing import Dict, Any
from fastapi import APIRouter, HTTPException, Depends
from app.core.database import new_supabase_admin, run_db
from app.core.dependencies import get_current_user, CurrentUser

router = APIRouter(prefix="/api", tags=["potd"])


@router.get("/problem/potd")
async def get_potd(user: CurrentUser = Depends(get_current_user)) -> Dict[str, Any]:
    user_id = user.user_id
    try:
        # F-20: problems has no public SELECT RLS policy anymore (the user-JWT
        # client would now get zero rows here) — explicit column selection
        # (never solution_code/test_cases) already made this endpoint safe at
        # the application layer, so service_role is fine; see problems.py's
        # get_problem()/run_diagnostic() for the same change. The problems
        # table itself is a fixed ~473-row catalogue (well under PostgREST's
        # 1000-row cap), so a single .execute() is safe here (F-13); it still
        # goes through run_db() so it doesn't block the event loop (F-12).
        supabase = new_supabase_admin()
        res = await run_db(supabase.table("problems").select(
            "problem_id, title, description, concept_tag, difficulty_level, hint_text"
        ).execute)

        all_problems = res.data or []
        if not all_problems:
            raise HTTPException(status_code=404, detail="No problems found.")

        # Deterministically select POTD based on current date
        today_str = datetime.utcnow().date().isoformat()
        hash_val = int(hashlib.md5(today_str.encode()).hexdigest(), 16)

        potd_idx = hash_val % len(all_problems)
        potd = all_problems[potd_idx]

        # Determine if current user solved it
        solved_res = await run_db(supabase.table("session_events").select("event_id").eq("student_id", user_id).eq("problem_id", potd["problem_id"]).eq("final_verdict", "Accepted").execute)
        potd["is_solved"] = len(solved_res.data) > 0 if solved_res.data else False

        return {"status": "success", "data": potd}

    except Exception as e:
        from app.core.logging import logger
        logger.error("operation failed", exc_info=True)
        raise HTTPException(status_code=500, detail="An internal error occurred.")
