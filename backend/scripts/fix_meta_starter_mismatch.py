#!/usr/bin/env python3
"""One-off data-repair script (2026-12-09).

Fixes two problems in `public.problems`:

1. For all 442 rows carrying `starter_code._meta` (the PR #27 modern format),
   `starter_code.python` and `starter_code.javascript` were overwritten at
   some later point by `generate_starters.py`'s pre-PR27 stdin-script
   scaffold (`def solve(lines): ...` / `function solve(lines) {...}`) - a
   scaffold that does NOT define the class/function the grading harness
   actually calls (`piston.py`'s `wrap_code()` instantiates `Solution()` and
   calls `.{function_name}(...)` for Python, or calls `{function_name}(...)`
   directly for JavaScript). Every Python/JavaScript submission starting
   from the displayed starter would hit a NameError/ReferenceError. This
   script regenerates `starter_code.python`/`.javascript` to match each
   row's own `_meta.function_name`/`parameters`. `java`/`cpp` are left
   untouched — the harness never wraps those languages, so the existing
   full standalone stdin program is what's actually executed and already
   works.

2. 55 of those 442 rows have `_meta.function_name == "__init__"` - the
   original scraper that built `problems_db/final_problems_db.json` picked
   up a preceding helper class's constructor (TreeNode/ListNode/Node) instead
   of the real `Solution` method. This script re-derives the correct method
   name from that same JSON file's `code_snippets.python`/`code_snippets.java`
   Solution-class body wherever the title still matches; unresolvable rows
   are left alone and reported.

3. Builds brand-new rows (meta + test_cases + all 4 language starters) for
   the 31 titles that never got a PR #27 upgrade at all - hand-authored
   function_name/parameters per title (see FIX_31 below), reusing the
   existing test values (just reshaped: one JSON-encoded arg per stdin line,
   matching the harness convention), and reusing `starter_gen.py`'s
   `_generate_java`/`_generate_cpp` (forced to the "multiline" input type,
   which is exactly what the new per-arg-per-line test_cases format is) for
   java/cpp, since those aren't meta-wrapped and that scaffold already works.

Writes nothing until `DRY_RUN=0` is set; defaults to a dry run that prints a
summary and a few full before/after diffs for manual review.
"""
from __future__ import annotations

import ast
import json
import os
import re
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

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
from app.services.starter_gen import (  # noqa: E402
    _generate_java,
    _generate_cpp,
    infer_output_type,
)

PROBLEMS_JSON = BACKEND.parent / "problems_db" / "final_problems_db.json"

IS_DRY_RUN = os.environ.get("DRY_RUN", "1") not in ("0", "false", "False")


# ---------------------------------------------------------------------------
# Part 1/2: fix existing 442 _meta rows (function_name + python/js starters)
# ---------------------------------------------------------------------------

def load_problems_db_by_title() -> Dict[str, dict]:
    if not PROBLEMS_JSON.exists():
        return {}
    with PROBLEMS_JSON.open(encoding="utf-8") as f:
        data = json.load(f)
    out: Dict[str, dict] = {}
    for p in data:
        t = (p.get("title") or "").strip()
        if t and t not in out:
            out[t] = p
    return out


SOLUTION_METHOD_RE = re.compile(
    r"class\s+Solution\b.*?(?:\n(?P<body>(?:[ \t].*\n?)*))", re.MULTILINE
)
DEF_RE = re.compile(r"^\s*def\s+(\w+)\s*\(self[^)]*\)", re.MULTILINE)


def find_real_method_name(code_snippets: dict) -> Optional[str]:
    """Find the real Solution method name from a LeetCode python snippet,
    skipping any `__init__` picked up from a commented-out helper class."""
    py = code_snippets.get("python") or code_snippets.get("python3") or ""
    m = SOLUTION_METHOD_RE.search(py)
    body = m.group("body") if m else py
    for name in DEF_RE.findall(body):
        if name != "__init__":
            return name
    return None


def default_for_json(value: Any) -> Tuple[str, str]:
    """Return (python_default, js_default) literal source for a stub return."""
    if isinstance(value, bool):
        return "False", "false"
    if isinstance(value, int):
        return "0", "0"
    if isinstance(value, float):
        return "0.0", "0.0"
    if isinstance(value, str):
        return '""', '""'
    if isinstance(value, list):
        return "[]", "[]"
    if isinstance(value, dict):
        return "{}", "{}"
    return "None", "null"


def first_expected_value(test_cases: list) -> Any:
    for tc in test_cases or []:
        if isinstance(tc, dict) and "expected_output" in tc:
            raw = tc["expected_output"]
            try:
                return json.loads(raw)
            except Exception:
                try:
                    return ast.literal_eval(raw)
                except Exception:
                    return raw
    return None


def build_python_stub(function_name: str, parameters: List[str], default: str) -> str:
    params = ", ".join(parameters)
    sep = ", " if params else ""
    return (
        f"class Solution:\n"
        f"    def {function_name}(self{sep}{params}):\n"
        f"        # your code\n"
        f"        return {default}\n"
    )


def build_js_stub(function_name: str, parameters: List[str], default: str) -> str:
    params = ", ".join(parameters)
    return (
        f"var {function_name} = function({params}) {{\n"
        f"    // your code\n"
        f"    return {default};\n"
        f"}};\n"
    )


def fetch_all_rows(sb, columns: str) -> List[dict]:
    rows: List[dict] = []
    page = 500
    offset = 0
    while True:
        res = (
            sb.table("problems")
            .select(columns)
            .range(offset, offset + page - 1)
            .execute()
        )
        data = res.data or []
        rows.extend(data)
        if len(data) < page:
            break
        offset += page
    return rows


def fetch_meta_rows(sb) -> List[dict]:
    all_rows = fetch_all_rows(sb, "problem_id,title,test_cases,starter_code")
    return [r for r in all_rows if isinstance(r.get("starter_code"), dict) and "_meta" in r["starter_code"]]


def process_meta_rows(sb, problems_db_by_title: Dict[str, dict]) -> dict:
    rows = fetch_meta_rows(sb)
    print(f"Fetched {len(rows)} rows with starter_code._meta")

    fixed_fn = 0
    unresolved_fn: List[str] = []
    updated = 0
    diffs_shown = 0

    for row in rows:
        starter = row.get("starter_code") or {}
        meta = dict(starter.get("_meta") or {})
        fn = meta.get("function_name")
        params = meta.get("parameters") or []

        if fn == "__init__":
            src = problems_db_by_title.get(row["title"])
            new_fn = find_real_method_name(src.get("code_snippets") or {}) if src else None
            if new_fn:
                meta["function_name"] = new_fn
                fn = new_fn
                fixed_fn += 1
            else:
                unresolved_fn.append(row["title"])
                continue  # leave this row alone entirely - don't guess

        if not isinstance(fn, str) or not fn.isidentifier() or any(
            not isinstance(p, str) or not p.isidentifier() for p in params
        ):
            unresolved_fn.append(f"{row['title']} (bad identifier: fn={fn!r} params={params!r})")
            continue

        default_val = first_expected_value(row.get("test_cases") or [])
        py_default, js_default = default_for_json(default_val)

        new_py = build_python_stub(fn, params, py_default)
        new_js = build_js_stub(fn, params, js_default)

        try:
            compile(new_py, "<generated>", "exec")
        except SyntaxError as e:
            unresolved_fn.append(f"{row['title']} (generated python failed to compile: {e})")
            continue

        new_starter = dict(starter)
        new_starter["_meta"] = meta
        new_starter["python"] = new_py
        new_starter["javascript"] = new_js

        if new_starter == starter:
            continue

        if IS_DRY_RUN and diffs_shown < int(os.environ.get("MAX_DIFFS", "3")):
            print("=" * 70)
            print(f"{row['title']}  (fn={fn}, params={params})")
            print("--- python ---")
            print(new_py)
            print("--- javascript ---")
            print(new_js)
            diffs_shown += 1

        if not IS_DRY_RUN:
            sb.table("problems").update({"starter_code": new_starter}).eq(
                "problem_id", row["problem_id"]
            ).execute()
        updated += 1

    return {
        "total": len(rows),
        "fixed_function_name": fixed_fn,
        "unresolved_function_name": unresolved_fn,
        "updated": updated,
    }


# ---------------------------------------------------------------------------
# Part 3: build the 31 never-upgraded rows from scratch
# ---------------------------------------------------------------------------

# title -> (function_name, [parameters])
FIX_31: Dict[str, Tuple[str, List[str]]] = {
    "Binary Search": ("search", ["nums", "target"]),
    "Coin Change": ("coinChange", ["coins", "amount"]),
    "Combinations": ("combine", ["n", "k"]),
    "Count Vowels": ("countVowels", ["s"]),
    "Edit Distance": ("minDistance", ["word1", "word2"]),
    "Factorial": ("factorial", ["n"]),
    "Find Max": ("findMax", ["nums"]),
    "FizzBuzz Single": ("fizzBuzz", ["n"]),
    "Intersection of Two Arrays": ("intersection", ["nums1", "nums2"]),
    "Invert Binary Tree": ("invertTree", ["root"]),
    "Is Even": ("isEven", ["n"]),
    "K-th Symbol in Grammar": ("kthGrammar", ["n", "k"]),
    "Longest Increasing Subsequence": ("lengthOfLIS", ["nums"]),
    "Longest Repeating Character Replacement": ("characterReplacement", ["s", "k"]),
    "Lowest Common Ancestor of BST": ("lowestCommonAncestor", ["root", "p", "q"]),
    "Max of Three": ("maxOfThree", ["a", "b", "c"]),
    "Merge Sorted Arrays": ("mergeSortedArrays", ["arr1", "arr2"]),
    "Min Cost Climbing Stairs": ("minCostClimbingStairs", ["cost"]),
    "Move Zeroes": ("moveZeroes", ["nums"]),
    "Multiply Two Numbers": ("multiply", ["a", "b"]),
    "Palindrome Check": ("isPalindrome", ["s"]),
    "Permutation in String": ("checkInclusion", ["s1", "s2"]),
    "Prime Check": ("isPrime", ["n"]),
    "Print Squares": ("printSquares", ["n"]),
    "Remove Duplicates": ("removeDuplicates", ["nums"]),
    "Reverse Array": ("reverseArray", ["nums"]),
    "Reverse String": ("reverseString", ["s"]),
    "String Compression": ("compress", ["s"]),
    "Subarray Sum Equals K": ("subarraySum", ["nums", "k"]),
    "Sum of N": ("sumOfN", ["n"]),
    "Three Sum": ("threeSum", ["nums"]),
}


def reshape_test_case(old_input: str, old_expected: str) -> Tuple[str, str]:
    """Old shape: comma-joined python-literal args, python-literal output.
    New shape: one json.dumps'd arg per stdin line, json-encoded expected."""
    args = list(ast.literal_eval(f"({old_input},)"))
    new_input = "\n".join(json.dumps(a) for a in args)

    try:
        expected_val = ast.literal_eval(old_expected)
    except Exception:
        expected_val = old_expected  # bare word e.g. "Fizz" -> treat as the string itself
    new_expected = json.dumps(expected_val, separators=(",", ":"))
    return new_input, new_expected


def fetch_old_rows(sb) -> List[dict]:
    all_rows = fetch_all_rows(
        sb, "problem_id,title,concept_tag,difficulty_level,description,test_cases,starter_code"
    )
    return [r for r in all_rows if not (isinstance(r.get("starter_code"), dict) and "_meta" in r["starter_code"])]


def build_new_row_starter(title: str, fn: str, params: List[str], new_test_cases: List[dict]) -> dict:
    first_expected = None
    for tc in new_test_cases:
        try:
            first_expected = json.loads(tc["expected_output"])
            break
        except Exception:
            continue
    py_default, js_default = default_for_json(first_expected)

    out_type = infer_output_type(new_test_cases[0]["expected_output"] if new_test_cases else None)
    example_input = new_test_cases[0]["input"] if new_test_cases else ""

    java_code = _generate_java("multiline", out_type, example_input.replace("\n", "\\n"), "", False)
    cpp_code = _generate_cpp("multiline", out_type, example_input.replace("\n", "\\n"), "", False)

    return {
        "_meta": {"function_name": fn, "parameters": params, "compare_as_json": True},
        "python": build_python_stub(fn, params, py_default),
        "javascript": build_js_stub(fn, params, js_default),
        "java": java_code,
        "cpp": cpp_code,
    }


def process_31(sb) -> dict:
    rows = fetch_old_rows(sb)
    print(f"\nFetched {len(rows)} never-upgraded rows")

    missing_from_table: List[str] = [t for t in FIX_31 if t not in {r["title"] for r in rows}]
    extra_in_table: List[str] = [r["title"] for r in rows if r["title"] not in FIX_31]
    if missing_from_table:
        print(f"WARNING: titles in FIX_31 not found in DB: {missing_from_table}")
    if extra_in_table:
        print(f"WARNING: unupgraded DB titles with no FIX_31 entry (skipped): {extra_in_table}")

    updated = 0
    diffs_shown = 0
    for row in rows:
        title = row["title"]
        spec = FIX_31.get(title)
        if not spec:
            continue
        fn, params = spec

        new_tcs = []
        for tc in row.get("test_cases") or []:
            new_input, new_expected = reshape_test_case(tc["input"], tc["expected_output"])
            new_tcs.append({"input": new_input, "expected_output": new_expected, "is_hidden": False})

        new_starter = build_new_row_starter(title, fn, params, new_tcs)

        try:
            compile(new_starter["python"], "<generated>", "exec")
        except SyntaxError as e:
            print(f"SKIPPING {title}: generated python failed to compile: {e}")
            continue

        if IS_DRY_RUN and diffs_shown < int(os.environ.get("MAX_DIFFS", "3")):
            print("=" * 70)
            print(f"{title}  (fn={fn}, params={params})")
            print("--- test_cases ---")
            print(json.dumps(new_tcs, indent=2))
            print("--- python ---")
            print(new_starter["python"])
            print("--- javascript ---")
            print(new_starter["javascript"])
            print("--- java ---")
            print(new_starter["java"])
            diffs_shown += 1

        if not IS_DRY_RUN:
            sb.table("problems").update(
                {"test_cases": new_tcs, "starter_code": new_starter}
            ).eq("problem_id", row["problem_id"]).execute()
        updated += 1

    return {"total": len(rows), "updated": updated}


def main() -> int:
    print(f"[{'DRY RUN' if IS_DRY_RUN else 'LIVE'}]")
    sb = get_supabase_admin()
    problems_db_by_title = load_problems_db_by_title()
    print(f"Loaded {len(problems_db_by_title)} titles from {PROBLEMS_JSON.name}")

    r1 = process_meta_rows(sb, problems_db_by_title)
    print("\n--- Part 1/2 summary ---")
    print(json.dumps(r1, indent=2))

    r2 = process_31(sb)
    print("\n--- Part 3 summary ---")
    print(json.dumps(r2, indent=2))

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
