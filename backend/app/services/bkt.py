import time as _time
import numpy as np

# BKT Parameters (fixed, not learned)
#
# F-29 (2026-12-12): `bkt_params` was seeded during the Dec 10 roadmap sweep
# with one row per concept, but every row carries the exact same values as
# DEFAULT_BKT_PARAMS below (verified live: all 12 concept rows are
# l0=0.300, p_t=0.120, p_g=0.200, p_s=0.100) — the table exists but nothing
# has ever actually fitted per-concept parameters from real data.
# Checked whether there's enough session_events to do that now: 1536 rows
# total, but only across 10 student_ids, and 4 of those (500/410/401/208
# rows apiece, each confined to a 1-7 hour window) are clearly the Dec 9-11
# full-catalog QA scripts re-submitting every problem's own starter code
# once, not real students practicing — not behaviorally representative data
# an EM/method-of-moments fit could learn from. The remaining 6 real-looking
# accounts have 1-7 events each. That's not enough signal for a meaningful
# per-concept fit (least of all a per-concept one across 12 concepts), so
# faking one here would be worse than the flat default it would replace.
# Scoped this finding down to what's honestly fixable now: the in-process
# cache below never expired or could be invalidated (so a future real fit
# written to bkt_params would silently not take effect until every backend
# process restarted), and the no-rows-yet fallback path hit the DB on every
# single call instead of being cached at all. Both fixed with a simple TTL.
# Real per-concept fitting (and mastery decay/forgetting — also flagged by
# the audit, also not attempted here) needs a real corpus of organic student
# attempts first; this file is intentionally left serving the documented
# flat default until that exists.

from app.core.database import get_supabase

DEFAULT_BKT_PARAMS = (0.30, 0.12, 0.20, 0.10)

_BKT_CACHE_TTL_SECONDS = 300

bkt_cache: dict = {}
_bkt_cache_fetched_at: dict = {}

def get_bkt_params(concept: str):
    now = _time.time()
    fetched_at = _bkt_cache_fetched_at.get(concept)
    if fetched_at is not None and (now - fetched_at) < _BKT_CACHE_TTL_SECONDS:
        return bkt_cache[concept]

    params = DEFAULT_BKT_PARAMS
    try:
        supabase = get_supabase()
        res = supabase.table("bkt_params").select("*").eq("concept_tag", concept).execute()
        if res.data:
            p = res.data[0]
            params = (float(p['l0']), float(p['p_t']), float(p['p_g']), float(p['p_s']))
    except Exception:
        # Transient DB failure: prefer a stale cached value over silently
        # falling back to the default if we have one on hand.
        if concept in bkt_cache:
            return bkt_cache[concept]

    bkt_cache[concept] = params
    _bkt_cache_fetched_at[concept] = now
    return params

def invalidate_bkt_params_cache(concept: str | None = None) -> None:
    """Clear the in-process bkt_params cache for one concept, or all of them.

    Call this after writing new values to the `bkt_params` table (e.g. from
    a future fitting job) so the change is picked up on the next lookup
    instead of waiting out `_BKT_CACHE_TTL_SECONDS` or a process restart.
    """
    if concept is None:
        bkt_cache.clear()
        _bkt_cache_fetched_at.clear()
    else:
        bkt_cache.pop(concept, None)
        _bkt_cache_fetched_at.pop(concept, None)

# Behavioral penalty weights
LAMBDA_H = 0.15   # Hint usage — strongest indicator
LAMBDA_TAU = 0.10  # Time-on-task
LAMBDA_K = 0.05    # Attempt count
LAMBDA_C = 0.03    # Compile errors — weakest

# Penalty caps
K_MAX = 5          # Cap attempt penalty at 5 extra attempts
C_MAX = 10         # Cap compile error penalty at 10
TAU_MAX = 1200     # 20 minutes — beyond this, time penalty kicks in

# F-05: evidence weight scales with the problem's own difficulty_level, so a
# correct solve on "hard" counts for more BKT evidence than the same
# penalty-free solve on "easy" (previously every accepted submission fed the
# same w regardless of difficulty, at any difficulty, than two lucky easy
# guesses).
DIFFICULTY_WEIGHT = {"easy": 0.70, "medium": 1.00, "hard": 1.30}

def compute_effective_weight(
    result: int,        # r: 1 if correct, 0 if incorrect
    hint_used: bool,    # h: whether hint was used
    attempt_count: int, # k: total attempts
    compile_errors: int,# c: compile error count
    time_seconds: float, # τ: time on task
    difficulty: str = "medium",
) -> float:
    """
    Compute effective-correctness weight w = r × (1 - ρ) × difficulty_weight
    where ρ is the behavioral penalty.
    """
    if result == 0:
        return 0.0

    rho = (
        LAMBDA_H * (1 if hint_used else 0) +
        LAMBDA_K * min(max(0, attempt_count - 1), K_MAX) +
        LAMBDA_C * min(compile_errors, C_MAX) +
        LAMBDA_TAU * (1 if time_seconds > TAU_MAX else 0)
    )

    rho = min(rho, 1.0)  # Cap at 1.0
    w = result * (1 - rho) * DIFFICULTY_WEIGHT.get(difficulty, 1.0)
    # w feeds update_mastery() as a [0,1] blend weight between the
    # correct-update and incorrect-update BKT likelihoods, so it must stay
    # in-range even after the difficulty multiplier (e.g. a penalty-free hard
    # solve is 1.0 * 1.30 before clamping).
    return float(max(0.0, min(w, 1.0)))

def update_mastery(prior_mastery: float, w: float | None, concept_tag: str = "default") -> float:
    """
    Update mastery probability using BKT with graded evidence.

    w=None means "no evidence at all" (an already-solved resubmission, or an
    abandoned attempt) and is a true no-op: mastery is returned unchanged.
    This is NOT the same as w=0.0, which blends toward
    p_incorrect_given_L/p_incorrect_given_not_L below — i.e. treats the
    observation as a genuine wrong answer and correctly lowers mastery.
    Found 2026-12-10: both submit_code()'s already-Accepted path and
    abandon_problem() were passing 0.0 for "no evidence", which this
    function silently processed as "the student got it wrong," actively
    punishing mastery for resubmitting your own correct code or for
    abandoning a problem. Verified live in production: a resubmission of
    identical accepted code dropped mastery from 0.4955 to 0.2164.
    """
    if w is None:
        return float(prior_mastery)

    L = prior_mastery
    
    l0, p_t, p_g, p_s = get_bkt_params(concept_tag)
    
    # Blend between correct-update and incorrect-update using w
    p_correct_given_L = (1 - p_s)
    p_correct_given_not_L = p_g
    
    p_incorrect_given_L = p_s
    p_incorrect_given_not_L = (1 - p_g)
    
    # Weighted observation likelihood
    p_obs_given_L = w * p_correct_given_L + (1 - w) * p_incorrect_given_L
    p_obs_given_not_L = w * p_correct_given_not_L + (1 - w) * p_incorrect_given_not_L
    
    # Posterior via Bayes
    denominator = (p_obs_given_L * L + p_obs_given_not_L * (1 - L))
    if denominator == 0:
        p_L_given_obs = L
    else:
        p_L_given_obs = (p_obs_given_L * L) / denominator
    
    # Apply learning transition
    updated = p_L_given_obs + (1 - p_L_given_obs) * p_t
    
    return float(np.clip(updated, 0.0, 1.0))
