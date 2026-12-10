import pytest
from app.services.bkt import compute_effective_weight, update_mastery, get_bkt_params

def test_effective_correctness():
    eff1 = compute_effective_weight(result=1, hint_used=False, attempt_count=1, compile_errors=0, time_seconds=30)
    assert eff1 == 1.0
    
    eff2 = compute_effective_weight(result=1, hint_used=True, attempt_count=3, compile_errors=0, time_seconds=600)
    assert eff2 < 1.0

def test_difficulty_weighting():
    # Same clean solve (no penalties) at three difficulties should scale by
    # DIFFICULTY_WEIGHT, not be identical (F-05).
    easy = compute_effective_weight(result=1, hint_used=False, attempt_count=1, compile_errors=0, time_seconds=30, difficulty="easy")
    medium = compute_effective_weight(result=1, hint_used=False, attempt_count=1, compile_errors=0, time_seconds=30, difficulty="medium")
    hard = compute_effective_weight(result=1, hint_used=False, attempt_count=1, compile_errors=0, time_seconds=30, difficulty="hard")
    assert easy < medium == 1.0 <= hard
    assert hard <= 1.0  # still clamped into a valid BKT blend weight

def test_update_mastery():
    # Test increase
    new_mastery = update_mastery(0.5, 1.0, "basic_syntax")
    assert new_mastery > 0.5
    
    # Test decrease
    new_mastery = update_mastery(0.5, 0.0, "dynamic_programming")
    assert new_mastery < 0.5

def test_update_mastery_none_is_true_noop():
    # w=None ("no evidence either way" — an already-solved resubmission, or
    # an abandoned attempt) must leave mastery exactly unchanged. Found
    # 2026-12-10: both call sites were passing w=0.0 for this case instead,
    # which update_mastery() correctly treats as real wrong-answer evidence
    # and lowers mastery — verified live in prod dropping 0.4955 -> 0.2164
    # on a resubmission of identical already-accepted code.
    for prior in (0.0, 0.3, 0.5, 0.85, 1.0):
        assert update_mastery(prior, None, "hashing") == prior
    # And None must behave differently from 0.0 (the bug this guards against):
    assert update_mastery(0.5, None, "dynamic_programming") != update_mastery(0.5, 0.0, "dynamic_programming")
