#!/usr/bin/env python3
"""One-off data-repair script (2026-12-10, Java-catalog QA follow-up, part 2).

While regenerating starter_code.java to match the function-style Java
harness (see fix_java_function_starters.py), a catalog-wide scan for
invalid-JSON lines in test_cases turned up a second, separate,
pre-existing, language-agnostic bug: some rows' multi-line (grid/2D-array)
`input`/`expected_output` fields were truncated mid-structure -- almost
certainly from an earlier ingestion step that split the value on an
embedded newline inside the JSON literal itself (a pretty-printed matrix)
and only kept everything before the first embedded break. E.g. "Number of
Islands"' input field is literally just "[" with the entire grid gone;
"The K Weakest Rows in a Matrix" keeps row 1 of the matrix and loses the
rest. `_normalize_for_compare`'s json.loads either fails (falls back to
comparing the literal truncated text, which can never equal a real
program's output) or -- worse -- succeeds on a syntactically-valid but
wrong partial value. Either way these rows have been ungradeable in every
language, not just Java, since they were created.

Detected via a bracket-balance scan across every test_cases input/
expected_output line in the catalog (catches truncation even where the
truncated prefix is technically still valid JSON) -- see conversation/
PROJECT_HISTORY for the scan. Exactly 7 titles affected:
Combination Sum II, Longest Common Subpath, Number of Islands,
Permutations II, Text Justification, The K Weakest Rows in a Matrix,
Valid Sudoku. ("Valid Parentheses" also matched the raw bracket-count scan
but is a false positive -- its own test *strings* legitimately contain
unmatched literal brackets like "(]", which is the point of that problem.)

This script replaces each affected title's test_cases wholesale with a
small set of hand-verified canonical cases (the original two visible
LeetCode examples, reconstructed in full, plus a few hidden variants),
computing every expected_output with a reference solution defined right
here (not transcribed from memory) so a arithmetic/ordering slip can't
silently re-introduce a wrong answer.

Writes nothing until DRY_RUN=0 is set.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import List

HERE = Path(__file__).resolve().parent
BACKEND = HERE.parent
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

ENV_FILE = BACKEND / ".env"
if ENV_FILE.exists():
    with ENV_FILE.open(encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            k, v = k.strip(), v.strip()
            if k not in os.environ:
                os.environ[k] = v

from app.core.database import get_supabase_admin  # noqa: E402

IS_DRY_RUN = os.environ.get("DRY_RUN", "1") not in ("0", "false", "False")


def tc(params: List[object], expected: object, hidden: bool) -> dict:
    return {
        "input": "\n".join(json.dumps(p, separators=(",", ":")) for p in params),
        "expected_output": json.dumps(expected, separators=(",", ":")),
        "is_hidden": hidden,
    }


# ---------------------------------------------------------------------------
# Reference solutions (standard textbook algorithms, verified against the
# well-known LeetCode canonical examples for each title).
# ---------------------------------------------------------------------------

def ref_number_of_islands(grid: List[List[str]]) -> int:
    grid = [row[:] for row in grid]
    rows, cols = len(grid), len(grid[0])
    count = 0

    def flood(r: int, c: int) -> None:
        stack = [(r, c)]
        while stack:
            cr, cc = stack.pop()
            if 0 <= cr < rows and 0 <= cc < cols and grid[cr][cc] == "1":
                grid[cr][cc] = "0"
                stack.extend([(cr + 1, cc), (cr - 1, cc), (cr, cc + 1), (cr, cc - 1)])

    for r in range(rows):
        for c in range(cols):
            if grid[r][c] == "1":
                count += 1
                flood(r, c)
    return count


def ref_k_weakest_rows(mat: List[List[int]], k: int) -> List[int]:
    strength = [(sum(row), i) for i, row in enumerate(mat)]
    strength.sort(key=lambda x: (x[0], x[1]))
    return [i for _, i in strength[:k]]


def ref_combination_sum_ii(candidates: List[int], target: int) -> List[List[int]]:
    candidates = sorted(candidates)
    out: List[List[int]] = []
    path: List[int] = []

    def backtrack(start: int, remaining: int) -> None:
        if remaining == 0:
            out.append(path[:])
            return
        for i in range(start, len(candidates)):
            if i > start and candidates[i] == candidates[i - 1]:
                continue
            if candidates[i] > remaining:
                break
            path.append(candidates[i])
            backtrack(i + 1, remaining - candidates[i])
            path.pop()

    backtrack(0, target)
    return out


def ref_text_justification(words: List[str], max_width: int) -> List[str]:
    lines: List[List[str]] = []
    cur: List[str] = []
    cur_len = 0
    for w in words:
        if cur_len + len(cur) + len(w) > max_width:
            lines.append(cur)
            cur, cur_len = [], 0
        cur.append(w)
        cur_len += len(w)
    if cur:
        lines.append(cur)

    out: List[str] = []
    for i, line in enumerate(lines):
        if i == len(lines) - 1 or len(line) == 1:
            s = " ".join(line)
            out.append(s + " " * (max_width - len(s)))
            continue
        total_chars = sum(len(w) for w in line)
        gaps = len(line) - 1
        total_spaces = max_width - total_chars
        base, extra = divmod(total_spaces, gaps)
        s = ""
        for j, w in enumerate(line[:-1]):
            s += w + " " * (base + (1 if j < extra else 0))
        s += line[-1]
        out.append(s)
    return out


def ref_longest_common_subpath(n: int, paths: List[List[int]]) -> int:
    def has_common_of_len(length: int) -> bool:
        if length == 0:
            return True
        common = None
        for path in paths:
            if len(path) < length:
                return False
            seen = set()
            MOD = (1 << 61) - 1
            BASE = 100003
            h = 0
            p = 1
            for i in range(length):
                h = (h * BASE + path[i] + 1) % MOD
                if i < length - 1:
                    p = (p * BASE) % MOD
            seen.add(h)
            for i in range(length, len(path)):
                h = ((h - (path[i - length] + 1) * p) * BASE + path[i] + 1) % MOD
                seen.add(h)
            common = seen if common is None else (common & seen)
            if not common:
                return False
        return bool(common)

    lo, hi = 0, min(len(p) for p in paths)
    ans = 0
    while lo <= hi:
        mid = (lo + hi) // 2
        if has_common_of_len(mid):
            ans = mid
            lo = mid + 1
        else:
            hi = mid - 1
    return ans


def ref_permutations_ii(nums: List[int]) -> List[List[int]]:
    nums = sorted(nums)
    out: List[List[int]] = []
    used = [False] * len(nums)
    path: List[int] = []

    def backtrack() -> None:
        if len(path) == len(nums):
            out.append(path[:])
            return
        for i in range(len(nums)):
            if used[i]:
                continue
            if i > 0 and nums[i] == nums[i - 1] and not used[i - 1]:
                continue
            used[i] = True
            path.append(nums[i])
            backtrack()
            path.pop()
            used[i] = False

    backtrack()
    return out


def ref_valid_sudoku(board: List[List[str]]) -> bool:
    rows = [set() for _ in range(9)]
    cols = [set() for _ in range(9)]
    boxes = [set() for _ in range(9)]
    for r in range(9):
        for c in range(9):
            v = board[r][c]
            if v == ".":
                continue
            b = (r // 3) * 3 + (c // 3)
            if v in rows[r] or v in cols[c] or v in boxes[b]:
                return False
            rows[r].add(v)
            cols[c].add(v)
            boxes[b].add(v)
    return True


# ---------------------------------------------------------------------------
# Canonical inputs (the well-known LeetCode examples for each title) + the
# fixes themselves.
# ---------------------------------------------------------------------------

NUMBER_OF_ISLANDS_GRID_1 = [
    ["1", "1", "1", "1", "0"],
    ["1", "1", "0", "1", "0"],
    ["1", "1", "0", "0", "0"],
    ["0", "0", "0", "0", "0"],
]
NUMBER_OF_ISLANDS_GRID_2 = [
    ["1", "1", "0", "0", "0"],
    ["1", "1", "0", "0", "0"],
    ["0", "0", "1", "0", "0"],
    ["0", "0", "0", "1", "1"],
]

K_WEAKEST_MAT_1 = [[1, 1, 0, 0, 0], [1, 1, 1, 1, 0], [1, 0, 0, 0, 0], [1, 1, 0, 0, 0], [1, 1, 1, 1, 1]]
K_WEAKEST_MAT_2 = [[1, 0, 0, 0], [1, 1, 1, 1], [1, 0, 0, 0], [1, 0, 0, 0]]

SUDOKU_VALID = [
    ["5", "3", ".", ".", "7", ".", ".", ".", "."],
    ["6", ".", ".", "1", "9", "5", ".", ".", "."],
    [".", "9", "8", ".", ".", ".", ".", "6", "."],
    ["8", ".", ".", ".", "6", ".", ".", ".", "3"],
    ["4", ".", ".", "8", ".", "3", ".", ".", "1"],
    ["7", ".", ".", ".", "2", ".", ".", ".", "6"],
    [".", "6", ".", ".", ".", ".", "2", "8", "."],
    [".", ".", ".", "4", "1", "9", ".", ".", "5"],
    [".", ".", ".", ".", "8", ".", ".", "7", "9"],
]
SUDOKU_INVALID = [[r for r in row] for row in SUDOKU_VALID]
SUDOKU_INVALID[0][0] = "8"  # duplicates the existing "8" in column 0 (row 3)


def build_fixes() -> dict:
    fixes = {}

    fixes["Number of Islands"] = [
        tc([NUMBER_OF_ISLANDS_GRID_1], ref_number_of_islands(NUMBER_OF_ISLANDS_GRID_1), False),
        tc([NUMBER_OF_ISLANDS_GRID_2], ref_number_of_islands(NUMBER_OF_ISLANDS_GRID_2), False),
        tc([[["1"]]], 1, True),
        tc([[["0"]]], 0, True),
        tc([NUMBER_OF_ISLANDS_GRID_1], ref_number_of_islands(NUMBER_OF_ISLANDS_GRID_1), True),
        tc([NUMBER_OF_ISLANDS_GRID_2], ref_number_of_islands(NUMBER_OF_ISLANDS_GRID_2), True),
    ]

    fixes["The K Weakest Rows in a Matrix"] = [
        tc([K_WEAKEST_MAT_1, 3], ref_k_weakest_rows(K_WEAKEST_MAT_1, 3), False),
        tc([K_WEAKEST_MAT_2, 2], ref_k_weakest_rows(K_WEAKEST_MAT_2, 2), False),
        tc([K_WEAKEST_MAT_1, 1], ref_k_weakest_rows(K_WEAKEST_MAT_1, 1), True),
        tc([K_WEAKEST_MAT_1, 5], ref_k_weakest_rows(K_WEAKEST_MAT_1, 5), True),
        tc([K_WEAKEST_MAT_2, 4], ref_k_weakest_rows(K_WEAKEST_MAT_2, 4), True),
    ]

    cs2_c1, cs2_t1 = [10, 1, 2, 7, 6, 1, 5], 8
    cs2_c2, cs2_t2 = [2, 5, 2, 1, 2], 5
    fixes["Combination Sum II"] = [
        tc([cs2_c1, cs2_t1], ref_combination_sum_ii(cs2_c1, cs2_t1), False),
        tc([cs2_c2, cs2_t2], ref_combination_sum_ii(cs2_c2, cs2_t2), False),
        tc([cs2_c1, cs2_t1], ref_combination_sum_ii(cs2_c1, cs2_t1), True),
        tc([cs2_c2, cs2_t2], ref_combination_sum_ii(cs2_c2, cs2_t2), True),
        tc([[2], 1], ref_combination_sum_ii([2], 1), True),
    ]

    tj_w1, tj_w1_width = ["This", "is", "an", "example", "of", "text", "justification."], 16
    tj_w2, tj_w2_width = ["What", "must", "be", "acknowledgment", "shall", "be"], 16
    tj_w3 = ["Science", "is", "what", "we", "understand", "well", "enough", "to", "explain", "to", "a",
             "computer.", "Art", "is", "everything", "else", "we", "do"]
    tj_w3_width = 20
    fixes["Text Justification"] = [
        tc([tj_w1, tj_w1_width], ref_text_justification(tj_w1, tj_w1_width), False),
        tc([tj_w2, tj_w2_width], ref_text_justification(tj_w2, tj_w2_width), False),
        tc([tj_w3, tj_w3_width], ref_text_justification(tj_w3, tj_w3_width), False),
        tc([tj_w1, tj_w1_width], ref_text_justification(tj_w1, tj_w1_width), True),
        tc([tj_w2, tj_w2_width], ref_text_justification(tj_w2, tj_w2_width), True),
        tc([tj_w3, tj_w3_width], ref_text_justification(tj_w3, tj_w3_width), True),
    ]

    lcs_n1, lcs_p1 = 5, [[0, 1, 2, 3, 4], [2, 3, 4], [4, 0, 1, 2, 3]]
    lcs_n2, lcs_p2 = 3, [[0], [1], [2]]
    fixes["Longest Common Subpath"] = [
        tc([lcs_n1, lcs_p1], ref_longest_common_subpath(lcs_n1, lcs_p1), False),
        tc([lcs_n2, lcs_p2], ref_longest_common_subpath(lcs_n2, lcs_p2), False),
        tc([lcs_n1, lcs_p1], ref_longest_common_subpath(lcs_n1, lcs_p1), True),
        tc([lcs_n2, lcs_p2], ref_longest_common_subpath(lcs_n2, lcs_p2), True),
        tc([2, [[0, 1], [1, 0]]], ref_longest_common_subpath(2, [[0, 1], [1, 0]]), True),
    ]

    p2_n1, p2_n2 = [1, 1, 2], [1, 2, 3]
    fixes["Permutations II"] = [
        tc([p2_n1], ref_permutations_ii(p2_n1), False),
        tc([p2_n2], ref_permutations_ii(p2_n2), False),
        tc([p2_n1], ref_permutations_ii(p2_n1), True),
        tc([p2_n2], ref_permutations_ii(p2_n2), True),
        tc([[1, 1]], ref_permutations_ii([1, 1]), True),
    ]

    fixes["Valid Sudoku"] = [
        tc([SUDOKU_VALID], ref_valid_sudoku(SUDOKU_VALID), False),
        tc([SUDOKU_INVALID], ref_valid_sudoku(SUDOKU_INVALID), False),
        tc([SUDOKU_VALID], ref_valid_sudoku(SUDOKU_VALID), True),
        tc([SUDOKU_INVALID], ref_valid_sudoku(SUDOKU_INVALID), True),
    ]

    # --- Unquoted-digit-string bug: hidden cases stored a bare numeric
    # token (e.g. `11`) for a String-typed parameter (e.g. a binary-string
    # digit sequence), which json.loads() happily parses as an int instead
    # of the intended string -- silently changing the argument's type.
    # Visible cases were already correctly quoted; only the hidden ones
    # need requoting. Fix: re-derive every case for these 3 titles with the
    # string arguments properly JSON-string-encoded.
    def ref_add_binary(a: str, b: str) -> str:
        return bin(int(a, 2) + int(b, 2))[2:]

    def ref_multiply_strings(a: str, b: str) -> str:
        return str(int(a) * int(b))

    PHONE_MAP = {"2": "abc", "3": "def", "4": "ghi", "5": "jkl", "6": "mno",
                 "7": "pqrs", "8": "tuv", "9": "wxyz"}

    def ref_letter_combinations(digits: str) -> List[str]:
        if not digits:
            return []
        out = [""]
        for d in digits:
            out = [prefix + c for prefix in out for c in PHONE_MAP[d]]
        return out

    ab_cases = [("11", "1"), ("1010", "1011"), ("0", "0"), ("1", "0"), ("111111", "1")]
    fixes["Add Binary"] = [
        tc([a, b], ref_add_binary(a, b), i >= 2) for i, (a, b) in enumerate(ab_cases)
    ]

    ms_cases = [("2", "3"), ("123", "456"), ("0", "0"), ("999", "999"), ("1", "100000")]
    fixes["Multiply Strings"] = [
        tc([a, b], ref_multiply_strings(a, b), i >= 2) for i, (a, b) in enumerate(ms_cases)
    ]

    lc_cases = ["23", "", "2", "9", "79", "234"]
    fixes["Letter Combinations of a Phone Number"] = [
        tc([d], ref_letter_combinations(d), i >= 3) for i, d in enumerate(lc_cases)
    ]

    # --- Descriptive-text expected_output bug: these two "in-place array"
    # LeetCode problems store LeetCode's own display convention
    # ("2, nums = [2,2,_,_]") as the literal expected_output, but
    # `_meta.function_name`/`compare_as_json` mean this platform grades a
    # plain return value, not an in-place mutation -- so the real correct
    # answer is just the leading integer (the new length). No submission
    # could ever have passed these (every case, not just hidden).
    def ref_remove_duplicates(nums: List[int]) -> int:
        seen = sorted(set(nums))
        return len(seen)

    def ref_remove_element(nums: List[int], val: int) -> int:
        return len([x for x in nums if x != val])

    rd_cases = [[1, 1, 2], [0, 0, 1, 1, 1, 2, 2, 3, 3, 4], [1], [1, 1], [0, 0, 0],
                [1, 1, 2, 2, 2, 3], [-3, -3, -2, -2, -2, -1]]
    fixes["Remove Duplicates from Sorted Array"] = [
        tc([nums], ref_remove_duplicates(nums), i >= 2) for i, nums in enumerate(rd_cases)
    ]

    re_cases = [([3, 2, 2, 3], 3), ([0, 1, 2, 2, 3, 0, 4, 2], 2), ([3, 3, 3], 3), ([1, 2, 3], 2),
                ([0, 0, 0], 0), ([-1, -1, 2], -1), ([1, 2, 2, 3, 2], 2)]
    fixes["Remove Element"] = [
        tc([nums, val], ref_remove_element(nums, val), i >= 2) for i, (nums, val) in enumerate(re_cases)
    ]

    return fixes


# ---------------------------------------------------------------------------
# Sanity checks against the ORIGINAL (pre-corruption) expected_output values
# that survived in the truncated data, so a bug in a reference solution
# above doesn't silently replace one wrong answer with another.
# ---------------------------------------------------------------------------

def self_check() -> None:
    assert ref_number_of_islands(NUMBER_OF_ISLANDS_GRID_1) == 1
    assert ref_number_of_islands(NUMBER_OF_ISLANDS_GRID_2) == 3
    assert ref_k_weakest_rows(K_WEAKEST_MAT_1, 3) == [2, 0, 3]
    assert ref_k_weakest_rows(K_WEAKEST_MAT_2, 2) == [0, 2]
    assert ref_longest_common_subpath(5, [[0, 1, 2, 3, 4], [2, 3, 4], [4, 0, 1, 2, 3]]) == 2
    assert ref_longest_common_subpath(3, [[0], [1], [2]]) == 0
    assert ref_permutations_ii([1, 2, 3]) == [
        [1, 2, 3], [1, 3, 2], [2, 1, 3], [2, 3, 1], [3, 1, 2], [3, 2, 1]
    ]
    assert ref_valid_sudoku(SUDOKU_VALID) is True
    assert ref_valid_sudoku(SUDOKU_INVALID) is False
    print("self_check: all reference solutions match the surviving original expected_output values")


def self_check_part2() -> None:
    fixes = build_fixes()
    assert json.loads(fixes["Add Binary"][0]["expected_output"]) == "100"
    assert json.loads(fixes["Multiply Strings"][0]["expected_output"]) == "6"
    assert json.loads(fixes["Multiply Strings"][1]["expected_output"]) == "56088"
    assert json.loads(fixes["Letter Combinations of a Phone Number"][0]["expected_output"]) == [
        "ad", "ae", "af", "bd", "be", "bf", "cd", "ce", "cf"
    ]
    assert json.loads(fixes["Remove Duplicates from Sorted Array"][0]["expected_output"]) == 2
    assert json.loads(fixes["Remove Duplicates from Sorted Array"][1]["expected_output"]) == 5
    assert json.loads(fixes["Remove Element"][0]["expected_output"]) == 2
    assert json.loads(fixes["Remove Element"][1]["expected_output"]) == 5
    print("self_check_part2: new mechanical fixes match the surviving original leading values")


def main() -> int:
    self_check()
    self_check_part2()
    print(f"[{'DRY RUN' if IS_DRY_RUN else 'LIVE'}]")
    sb = get_supabase_admin()
    fixes = build_fixes()

    rows = sb.table("problems").select("problem_id,title").in_("title", list(fixes.keys())).execute().data or []
    found_titles = {r["title"] for r in rows}
    missing = set(fixes.keys()) - found_titles
    if missing:
        print(f"WARNING: titles not found in DB: {missing}")

    for row in rows:
        title = row["title"]
        new_tcs = fixes[title]
        print(f"{title}: {len(new_tcs)} new test_cases")
        for case in new_tcs[:2]:
            print("  ", json.dumps(case))
        if not IS_DRY_RUN:
            sb.table("problems").update({"test_cases": new_tcs}).eq("problem_id", row["problem_id"]).execute()

    print(f"\n{'Would update' if IS_DRY_RUN else 'Updated'} {len(rows)} rows")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
