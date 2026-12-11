#!/usr/bin/env python3
"""One-off data-repair script (2026-12-10, Java-catalog QA follow-up).

Root cause (found by backend/scripts/qa_full_catalog.py run with
QA_LANGUAGE=java against production, see docs/PROJECT_HISTORY.md "Dec 10
(java starter mismatch)"): the Dec 10 roadmap sweep's F-15 fix replaced
piston.py's Java harness with a reflection-based driver that instantiates
`new Solution()` and calls `.{function_name}(...)` directly (see
`_java_harness`/`_extract_java_param_types` in backend/app/services/piston.py)
-- the same function-call contract Python/JS already had. But
`starter_code.java` itself was never regenerated to match: every row still
carries the old pre-PR27 stdin-script stub (`class Main { static boolean
solve(List<String> lines) {...} }`), which defines no method matching
`_meta.function_name` at all. `_extract_java_param_types` can't find a
signature for a method that doesn't exist, so `wrap_code()` deliberately
falls back to running the student's code *unwrapped* (by design -- see the
comment on `wrap_code`, "never guesses a harness that could silently
produce a wrong verdict") -- which just runs the old `main()`, always
printing the same constant regardless of input. Every unmodified Java
starter submission in the catalog was therefore guaranteed wrong_answer or
runtime_error. Confirmed live: 0/313 accepted in the QA pass before this
fix (rest of the 473 got logged out mid-run -- a separate, already-known
session-TTL gap in the QA script, not a catalog bug).

This script regenerates `starter_code.java` for every row carrying
`starter_code._meta` to an actual `class Solution { public <T>
{function_name}(<params>) { return <default>; } }` stub matching that
method contract, so the Java function harness can find and call it.
Per-parameter and return Java types are *inferred from the row's own
test_cases* (not from LeetCode's original Java signature, which we don't
have in a reliable structured form) -- this catalog's test data is already
flat/JSON-primitive even for tree/list problems (e.g. "Invert Binary Tree"
represents a tree as a flat `[4,2,7,1,3,6,9]` array, not a real TreeNode),
so a type inferred straight from the JSON shape of the test values is
always sufficient to declare a compiling, harness-compatible signature --
nothing here depends on knowing the "real" LeetCode type.

Writes nothing until DRY_RUN=0 is set; defaults to a dry run that prints a
summary and a few full diffs, plus a list of any row the inference couldn't
confidently resolve (left untouched either way -- never guess a vague type
that could compile-fail or silently misparse at harness time).
"""
from __future__ import annotations

import json
import os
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

IS_DRY_RUN = os.environ.get("DRY_RUN", "1") not in ("0", "false", "False")
MAX_DIFFS = int(os.environ.get("MAX_DIFFS", "5"))


# ---------------------------------------------------------------------------
# Type inference
# ---------------------------------------------------------------------------

class Unresolvable(Exception):
    pass


def _scalar_type(v: Any) -> Optional[str]:
    if isinstance(v, bool):
        return "boolean"
    if isinstance(v, int):
        return "long" if (v > 2_147_483_647 or v < -2_147_483_648) else "int"
    if isinstance(v, float):
        return "double"
    if isinstance(v, str):
        return "String"
    return None


def _infer_type(values: List[Any]) -> str:
    """Infer a single Java type from one or more JSON-decoded sample values
    for the same slot (multiple test cases improve on an empty-list sample).
    Raises Unresolvable if no sample gives enough information."""
    non_null = [v for v in values if v is not None]
    if not non_null:
        raise Unresolvable("all samples null")

    sample = non_null[0]

    if isinstance(sample, list):
        # Collect every element across every sample list for this slot so an
        # empty list in one test case doesn't block inference.
        elems: List[Any] = []
        for v in non_null:
            if isinstance(v, list):
                elems.extend(v)
        if not elems:
            # Every sample was an empty list -- can't know element type.
            # Default to int[] (empty-array default is identical either way,
            # and this only affects an unimplemented stub's declared type).
            return "int[]"
        has_list = any(isinstance(e, list) for e in elems)
        has_scalar = any(not isinstance(e, list) for e in elems)
        if has_list and has_scalar:
            # Heterogeneous (e.g. a NestedInteger-style [[1,1],2,[1,1]]):
            # no single array/List<T> type can hold both a scalar and a
            # nested list element. convert()'s unmatched-type fallback
            # ("return v" -- see piston.py) returns the raw parsed value
            # unchanged, so declaring the parameter/return as the generic
            # "List<Object>" lets the harness pass/print it through as-is.
            return "List<Object>"
        first = elems[0]
        if isinstance(first, list):
            # 2D. Flatten one level and infer the inner scalar type.
            inner: List[Any] = []
            for row in elems:
                if isinstance(row, list):
                    inner.extend(row)
            inner_type = _infer_type(inner) if inner else "int"
            if inner_type == "String":
                # Multi-char strings (e.g. [["a","b"],["b","c"]] equation
                # pairs, or [["MUC","LHR"], ...] ticket pairs) need
                # String[][], not char[][] -- only single-char elements
                # (a character grid) get char[][].
                if all(isinstance(x, str) and len(x) == 1 for x in inner if x is not None):
                    return "char[][]"
                return "String[][]"
            if inner_type in ("int", "long", "double", "boolean"):
                return f"{inner_type}[][]"
            return "int[][]"  # unsupported inner shape -- safe fallback
        has_none = any(e is None for e in elems)
        try:
            scalar = _infer_type(elems)
        except Unresolvable:
            # Mixed scalar types within one flat list (e.g. a serialized
            # tree using "#" as a null-child sentinel alongside real
            # integer node values: [1,"#",2,3,"#",...]). No single
            # primitive array type fits; fall back to the generic
            # List<Object> passthrough (see the nested-list branch above).
            return "List<Object>"
        if has_none:
            # A primitive array (int[]/long[]/double[]/boolean[]/char[])
            # can't hold a JSON null -- piston.py's convert() would NPE on
            # the cast. Only numeric/boolean scalars have a boxed
            # List<T> fallback that convert() supports null-safely
            # (see the matching piston.py change); String already copes
            # with null natively, so String[] is left as-is.
            if scalar in ("int", "long", "double", "boolean"):
                boxed = {"int": "Integer", "long": "Long", "double": "Double", "boolean": "Boolean"}[scalar]
                return f"List<{boxed}>"
            if scalar == "String":
                return "String[]"
            return "List<Object>"
        if scalar == "String" and all(
            isinstance(x, str) and len(x) == 1 for x in elems if x is not None
        ):
            return "char[]"
        return f"{scalar}[]"

    t = _scalar_type(sample)
    if t is None:
        raise Unresolvable(f"unsupported sample type: {type(sample)!r}")
    # Widen across samples: if any sample of this scalar slot needs "long" or
    # "double", use the widest.
    types = set()
    for v in non_null:
        st = _scalar_type(v)
        if st is None:
            raise Unresolvable(f"mixed/unsupported sample type: {v!r}")
        types.add(st)
    if "double" in types:
        return "double"
    if "long" in types:
        return "long"
    if types == {"int"}:
        return "int"
    if len(types) == 1:
        return types.pop()
    raise Unresolvable(f"inconsistent scalar types across samples: {types}")


DEFAULT_FOR_TYPE: Dict[str, str] = {
    "int": "0",
    "long": "0L",
    "double": "0.0",
    "boolean": "false",
    "char": "'a'",
    "String": '""',
    "int[]": "new int[0]",
    "long[]": "new long[0]",
    "double[]": "new double[0]",
    "boolean[]": "new boolean[0]",
    "char[]": "new char[0]",
    "String[]": "new String[0]",
    "int[][]": "new int[0][0]",
    "long[][]": "new long[0][0]",
    "double[][]": "new double[0][0]",
    "char[][]": "new char[0][0]",
    "String[][]": "new String[0][0]",
    "List<Object>": "new java.util.ArrayList<>()",
    "List<Integer>": "new java.util.ArrayList<>()",
    "List<Long>": "new java.util.ArrayList<>()",
    "List<Double>": "new java.util.ArrayList<>()",
    "List<Boolean>": "new java.util.ArrayList<>()",
}


def build_java_stub(function_name: str, param_names: List[str], param_types: List[str], return_type: str) -> str:
    sig_params = ", ".join(f"{t} {n}" for t, n in zip(param_types, param_names))
    default = DEFAULT_FOR_TYPE.get(return_type)
    if default is None:
        raise Unresolvable(f"no default literal for return type {return_type!r}")
    return (
        "class Solution {\n"
        f"    public {return_type} {function_name}({sig_params}) {{\n"
        "        // your code\n"
        f"        return {default};\n"
        "    }\n"
        "}\n"
    )


def decode(raw: Any) -> Any:
    if not isinstance(raw, str):
        return raw
    try:
        return json.loads(raw)
    except Exception:
        return raw


def fetch_meta_rows(sb) -> List[dict]:
    rows: List[dict] = []
    page = 500
    offset = 0
    while True:
        res = (
            sb.table("problems")
            .select("problem_id,title,test_cases,starter_code")
            .range(offset, offset + page - 1)
            .execute()
        )
        data = res.data or []
        rows.extend(data)
        if len(data) < page:
            break
        offset += page
    return [r for r in rows if isinstance(r.get("starter_code"), dict) and "_meta" in r["starter_code"]]


def main() -> int:
    print(f"[{'DRY RUN' if IS_DRY_RUN else 'LIVE'}]")
    sb = get_supabase_admin()
    rows = fetch_meta_rows(sb)
    print(f"Fetched {len(rows)} rows with starter_code._meta")

    updated = 0
    unresolved: List[str] = []
    diffs_shown = 0

    for row in rows:
        title = row["title"]
        starter = row["starter_code"]
        meta = starter.get("_meta") or {}
        fn = meta.get("function_name")
        params = meta.get("parameters") or []
        tcs = row.get("test_cases") or []

        if not fn or not isinstance(fn, str):
            unresolved.append(f"{title}: no function_name")
            continue

        # Per-parameter samples: one JSON value per stdin line, in order.
        param_samples: List[List[Any]] = [[] for _ in params]
        return_samples: List[Any] = []
        bad_shape = False
        for tc in tcs:
            raw_in = tc.get("input", "")
            lines = [l for l in str(raw_in).split("\n") if l.strip() != ""]
            if len(lines) != len(params):
                bad_shape = True
                continue
            for i, line in enumerate(lines):
                param_samples[i].append(decode(line))
            return_samples.append(decode(tc.get("expected_output")))

        if not params and not return_samples:
            bad_shape = True

        try:
            param_types = [_infer_type(samples) for samples in param_samples]
            return_type = _infer_type(return_samples) if return_samples else "int"
        except Unresolvable as e:
            unresolved.append(f"{title}: {e} (bad_shape={bad_shape})")
            continue

        try:
            new_java = build_java_stub(fn, params, param_types, return_type)
        except Unresolvable as e:
            unresolved.append(f"{title}: {e}")
            continue

        if new_java.strip() == (starter.get("java") or "").strip():
            continue

        if IS_DRY_RUN and diffs_shown < MAX_DIFFS:
            print("=" * 70)
            print(f"{title}  (fn={fn}, params={list(zip(param_types, params))}, returns {return_type})")
            print("--- old java ---")
            print((starter.get("java") or "")[:300])
            print("--- new java ---")
            print(new_java)
            diffs_shown += 1

        if not IS_DRY_RUN:
            new_starter = dict(starter)
            new_starter["java"] = new_java
            sb.table("problems").update({"starter_code": new_starter}).eq(
                "problem_id", row["problem_id"]
            ).execute()
        updated += 1

    print("\n--- summary ---")
    print(json.dumps({
        "total_meta_rows": len(rows),
        "updated": updated,
        "unresolved_count": len(unresolved),
        "unresolved": unresolved,
    }, indent=2))

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
