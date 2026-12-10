import numpy as np

# BKT Parameters (fixed, not learned)

from app.core.database import get_supabase

bkt_cache = {}

def get_bkt_params(concept: str):
    if concept in bkt_cache:
        return bkt_cache[concept]
    
    try:
        supabase = get_supabase()
        res = supabase.table("bkt_params").select("*").eq("concept_tag", concept).execute()
        if res.data:
            p = res.data[0]
            params = (float(p['l0']), float(p['p_t']), float(p['p_g']), float(p['p_s']))
            bkt_cache[concept] = params
            return params
    except Exception:
        pass
    
    # Fallback to defaults
    return (0.30, 0.12, 0.20, 0.10)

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
