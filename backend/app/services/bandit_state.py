"""Per-student LinUCB persistence with correct reward attribution.

Two problems this module exists to fix (see docs/roadmap/AUDIT_FINDINGS.md
F-06/F-07/F-08, and backend/migrations/2026_12_10_*.sql for the schema side):

1. agent_state is keyed by student_id, but the reward for the problem a
   student just finished must be attributed to the (action, context) pair
   that was actually chosen when the student was routed to THAT problem --
   not to whatever action the agent is about to pick for the NEXT problem,
   and not using a context vector recomputed after the outcome is already
   known. bandit_decisions is the decision log that makes this possible:
   log_bandit_decision() is called once an action has been chosen to route
   the student to a given problem; claim_bandit_decision() is called when
   that problem's submission comes in, atomically consuming the matching
   row so a concurrent duplicate submit can't double-train on it.

2. Updating agent_state is a read-modify-write of a JSON blob computed in
   Python (the LinUCB update needs numpy matrix inversion, which can't run
   inside a Postgres function), so two concurrent submits for the same
   student racing on the same row would otherwise silently lose one side's
   update. update_agent_state_atomic() guards this with an optimistic
   version check and retries the whole read-compute-write cycle on conflict.
"""
from __future__ import annotations

from typing import Callable, Optional

import numpy as np


def claim_bandit_decision(admin, student_id: str, problem_id: str) -> Optional[dict]:
    """Atomically consume the most recent pending decision that routed
    `student_id` to `problem_id`. Returns None if there is no such decision
    (e.g. the student navigated to a problem the bandit never recommended,
    or a concurrent request already claimed it) -- callers should simply
    skip the bandit training step in that case."""
    res = admin.rpc(
        "claim_bandit_decision",
        {"p_student_id": student_id, "p_problem_id": problem_id},
    ).execute()
    rows = res.data or []
    return rows[0] if rows else None


def log_bandit_decision(admin, student_id: str, problem_id: str, action_idx: int, context: np.ndarray) -> None:
    """Record that `action_idx`, chosen under `context`, is what routed
    `student_id` to `problem_id`. Consumed later by claim_bandit_decision()
    when that problem is submitted."""
    admin.table("bandit_decisions").insert({
        "student_id": student_id,
        "problem_id": problem_id,
        "action_idx": int(action_idx),
        "context": [float(v) for v in context.tolist()],
    }).execute()


def update_agent_state_atomic(
    admin,
    student_id: str,
    mutate_fn: Callable[[Optional[dict]], tuple[dict, dict]],
    max_retries: int = 3,
) -> bool:
    """Read-modify-write agent_state for `student_id` with optimistic
    concurrency. `mutate_fn(db_row)` must be pure/idempotent -- it is called
    fresh on every retry with whatever the current row looks like -- and
    must return (a_matrices_json, b_vectors_json) to persist.

    Returns True once the write lands, False if every retry lost the race
    (another writer kept winning); callers should treat False as "this
    submission's grading/mastery already landed via record_submission(),
    the bandit just didn't get this one update" rather than as a failure
    that should be surfaced to the student.
    """
    for _ in range(max_retries):
        res = admin.table("agent_state").select("*").eq("student_id", student_id).execute()
        row = res.data[0] if res.data else None
        prior_version = row.get("version", 0) if row else 0

        a_json, b_json = mutate_fn(row)

        if row is None:
            try:
                admin.table("agent_state").insert({
                    "student_id": student_id,
                    "a_matrices": a_json,
                    "b_vectors": b_json,
                    "version": 1,
                }).execute()
                return True
            except Exception:
                # Someone else inserted the first row for this student
                # between our select and our insert -- fall through and
                # retry as an update.
                continue

        updated = (
            admin.table("agent_state")
            .update({"a_matrices": a_json, "b_vectors": b_json, "version": prior_version + 1})
            .eq("student_id", student_id)
            .eq("version", prior_version)
            .execute()
        )
        if updated.data:
            return True
        # version mismatch: a concurrent writer updated the row between our
        # select and our update. Retry: re-read, recompute from the new
        # state, try again.
    return False
