from typing import Dict, Any
from fastapi import APIRouter, HTTPException
from app.core.database import get_supabase_admin, run_db

router = APIRouter(prefix="/api", tags=["leaderboard"])


@router.get("/leaderboard")
async def get_leaderboard() -> Dict[str, Any]:
    try:
        # Leaderboard is public — use the admin client, no per-user JWT. The
        # previous version referenced `user.jwt` without declaring a `user`
        # dependency, which raised NameError on every call.
        # Uses the get_leaderboard_stats RPC defined in schema.sql to offload
        # aggregation to Postgres. F-25: the RPC itself now filters to
        # leaderboard_opt_in = TRUE rows (default FALSE) and no longer
        # returns user_id — display_name + rank is all this needs, and the
        # old version exposed internal user_id to any unauthenticated caller.
        supabase = get_supabase_admin()
        res = await run_db(supabase.rpc("get_leaderboard_stats").execute)

        leaderboard = []
        if res.data:
            for row in res.data:
                leaderboard.append({
                    "display_name": row["display_name"],
                    "solved_count": row["solved_count"],
                    "avg_mastery": round(float(row["avg_mastery"]), 3)
                })

        return {"status": "success", "data": leaderboard}
    except Exception as e:
        from app.core.logging import logger
        logger.error("operation failed", exc_info=True)
        raise HTTPException(status_code=500, detail="An internal error occurred.")
