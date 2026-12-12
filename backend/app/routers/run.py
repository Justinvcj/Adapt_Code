"""The "Run" endpoint (F-35): a sandbox dry-run the student can hit from the
editor's Run button, separate from /api/submit.

Deliberately narrow in scope, and deliberately NOT shared code with
submit_code() in app/routers/problems.py (another session owns that
function right now — see docs/roadmap/AUDIT_FINDINGS.md F-35):

- Only ever executes the problem's VISIBLE/example test case(s) — never the
  hidden grading set. Mirrors the same leak class that
  `_strip_answer_fields()` in problems.py already closed for solution_code
  and hidden test cases (2026-12-10).
- Writes NOTHING: no mastery/BKT update, no session_events row, no LinUCB
  bandit update, no submit-quota consumption. Run is a dry-run for the
  student; Submit is the only endpoint that is allowed to change grading
  state. If a future change needs Run to share logic with submit_code(),
  duplicate the small bit needed rather than refactoring submit_code().
- Rate-limited independently of /api/submit's 20/minute, since every call is
  a real Piston call against the same single-instance sandbox (see F-14 /
  piston.py's PISTON_MAX_CONCURRENT for the back-pressure layer underneath
  both endpoints).
"""
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from typing import List, Optional

from app.core.dependencies import get_current_user, CurrentUser
from app.core.rate_limit import limiter
from app.services.piston import run_visible_cases, PistonBusyError
from app.routers.problems import _resolve_problem_id, get_problem

router = APIRouter(prefix="/api", tags=["run"])

# Visible example sets in this catalog are always tiny (1-3 cases) — this is
# just a hard ceiling so a malformed/future problem row can't turn one Run
# click into an unbounded number of Piston calls.
_MAX_RUN_CASES = 5


class RunRequest(BaseModel):
    problem_id: str
    code: str = Field(..., max_length=50000)
    language: str = "python"


class RunCaseResult(BaseModel):
    input: str
    expected_output: str
    actual_output: str
    passed: bool
    verdict: str


class RunResponse(BaseModel):
    verdict: str
    passed: int
    total: int
    results: List[RunCaseResult]


@router.post("/run", response_model=RunResponse)
@limiter.limit("15/minute")
async def run_code(
    request: Request,
    req: RunRequest,
    user: CurrentUser = Depends(get_current_user),
):
    # Same language allowlist as /api/submit (2026-12-10: JS/C++ dropped to
    # cut load on the single-EC2-instance Piston sandbox).
    if req.language not in ("python", "java"):
        raise HTTPException(status_code=400, detail=f"Unsupported language: {req.language}")

    problem_uuid = await _resolve_problem_id(req.problem_id)
    problem = await get_problem(user.jwt, problem_uuid)

    all_cases = problem.get("test_cases") or []
    visible_cases = [tc for tc in all_cases if not (isinstance(tc, dict) and tc.get("is_hidden"))]
    # Defensive fallback for a malformed row where every case is flagged
    # hidden — Run should still show *something* rather than silently run
    # zero cases and report a hollow "0/0 accepted".
    if not visible_cases and all_cases:
        visible_cases = all_cases[:1]
    visible_cases = visible_cases[:_MAX_RUN_CASES]

    starter = problem.get("starter_code") or {}
    function_meta = starter.get("_meta") if isinstance(starter, dict) else None

    try:
        execution = await run_visible_cases(req.code, req.language, visible_cases, function_meta=function_meta)
    except PistonBusyError:
        raise HTTPException(status_code=503, detail="Sandbox is busy — try again in a few seconds.")

    # run_visible_cases() can also report busy without raising (it hit the
    # semaphore timeout partway through a multi-case run) — same 503, not a
    # misleading partial verdict.
    if execution.get("busy"):
        raise HTTPException(status_code=503, detail="Sandbox is busy — try again in a few seconds.")

    return RunResponse(
        verdict=execution["verdict"],
        passed=execution["passed"],
        total=execution["total"],
        results=[RunCaseResult(**r) for r in execution["results"]],
    )
