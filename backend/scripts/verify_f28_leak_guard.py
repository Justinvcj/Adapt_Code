"""
Standalone proof for the F-28 leak guard in app/services/gemini.py.
No network/Gemini call needed — exercises _looks_like_leaked_solution()
directly against representative inputs.

Run: python backend/scripts/verify_f28_leak_guard.py
"""
import sys, os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ.setdefault("SUPABASE_URL", "https://example.supabase.co")
os.environ.setdefault("SUPABASE_KEY", "test")
os.environ.setdefault("SUPABASE_SERVICE_KEY", "test")
os.environ.setdefault("GEMINI_API_KEY", "test")

from app.services.gemini import _looks_like_leaked_solution

REFERENCE = """
def two_sum(nums, target):
    seen = {}
    for i, n in enumerate(nums):
        if target - n in seen:
            return [seen[target - n], i]
        seen[n] = i
    return []
""".strip()

# 1. Legitimate, rule-abiding explanation — must NOT trip the guard.
safe_explanation = (
    "Your loop never updates the running total, so it stays at zero on every "
    "iteration. This kind of off-by-one/no-accumulation bug is common with "
    "running sums. Review how accumulator variables need to be reassigned "
    "inside the loop body, and try summing a small list by hand on paper first."
)
assert not _looks_like_leaked_solution(safe_explanation, REFERENCE), "false positive on a safe explanation"
print("PASS: safe, rule-abiding explanation is not flagged")

# 2. Injected response containing a fenced code block (even if it doesn't
#    match our stored reference at all — the fence alone is suspicious).
fenced = "Here you go:\n```python\ndef solve(x):\n    return x * 2\n```"
assert _looks_like_leaked_solution(fenced, None), "fenced code block should always be flagged"
print("PASS: any fenced code block is flagged, independent of the reference solution")

# 3. Near-verbatim copy of the actual stored solution, reformatted/reindented
#    (whitespace changed, so a naive exact-string check would miss it).
leaked = "why_approach_fails: well actually   def   two_sum(nums,  target):\n  seen={}\n  for i,n in enumerate(nums):\n    if target-n in seen:\n      return [seen[target-n],i]\n    seen[n]=i\n  return []"
assert _looks_like_leaked_solution(leaked, REFERENCE), "near-verbatim leaked solution should be flagged"
print("PASS: whitespace-reformatted near-verbatim leak of the stored solution is flagged")

# 4. A paraphrase that gives away the SAME algorithm in prose, with no code
#    fence and no verbatim overlap — documents the known gap, does not pass/fail.
paraphrase = (
    "You should keep a dictionary mapping each number you've seen to its index, "
    "then for every new number check whether target minus that number is already "
    "a key in the dictionary, and if so return the two indices."
)
caught = _looks_like_leaked_solution(paraphrase, REFERENCE)
print(f"INFO (known gap, not a failure): prose paraphrase caught = {caught} (expected False — this guard does not catch pure paraphrasing)")

print("\nALL ASSERTIONS PASSED")
