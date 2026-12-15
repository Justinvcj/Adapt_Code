from typing import Dict, Any
from fastapi import APIRouter, HTTPException, Depends
from app.core.database import new_supabase_admin, run_db
from app.core.dependencies import get_current_user, CurrentUser

router = APIRouter(prefix="/api", tags=["history"])


@router.get("/history")
async def get_history(page: int = 1, limit: int = 20, user: CurrentUser = Depends(get_current_user)) -> Dict[str, Any]:
    user_id = user.user_id
    try:
        limit = max(1, min(limit, 50))
        offset = (page - 1) * limit

        # Supabase API joins using select("..., problems(title)"). Already
        # client-paginated (limit capped at 50 above) — F-13 is a non-issue
        # here, this just needed the F-12 threadpool offload.
        #
        # Found 2026-12-15: this embedded `problems(title)` join 500'd for
        # every single call (student_id filter still applied, so no extra
        # exposure) because the user-JWT client lost SELECT on `problems`
        # entirely in the Dec 12 F-19/F-20 lockdown
        # (2026_12_12_lock_down_problems_select.sql) -- that fix migrated
        # every OTHER call site that reads `problems` to the service-role
        # client, but this one was missed since it reaches `problems` only
        # implicitly, through a join, not a direct `.table("problems")`
        # call. Switched to new_supabase_admin() like the rest.
        admin = new_supabase_admin()
        res = await run_db(admin.table("session_events").select(
            "event_id, concept_tag, difficulty_level, final_verdict, timestamp, problems(title)"
        ).eq("student_id", user_id).order("timestamp", desc=True).range(offset, offset + limit - 1).execute)

        return {"status": "success", "data": res.data}
    except Exception as e:
        from app.core.logging import logger
        logger.error("operation failed", exc_info=True)
        raise HTTPException(status_code=500, detail="An internal error occurred.")
