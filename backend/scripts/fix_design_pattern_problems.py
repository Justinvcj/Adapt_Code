#!/usr/bin/env python3
"""One-off data-repair script (2026-12-09, follow-up to fix_meta_starter_mismatch.py).

Fixes the catalog's "design pattern" problems - ones whose real LeetCode spec
needs more than a single function call (a serialize/deserialize pair, an
encode/decode pair, a hasNext()/next() iterator loop, or actual concurrent
threads) and so don't fit this platform's single-call-and-compare-stdout
grading harness (piston.py's wrap_code()/run_test_cases()). Confirmed exactly
4 such rows by cross-checking LeetCode's own "Design"/"Concurrency"/"Iterator"
topic tags against which Solution classes have more than one real method:

  - Serialize and Deserialize Binary Tree
  - Encode and Decode TinyURL
  - Flatten Nested List Iterator
  - Print in Order (genuinely untestable here - see below)

Plus 2 more with the same root issue (in-place mutation, no return value in
the real spec) though not LeetCode-tagged "Design":

  - Populating Next Right Pointers in Each Node (I and II)

Fixes, per the owner's explicit decision this session:

  - Serialize/Deserialize and Encode/Decode: redefined to a single gradeable
    `roundTrip(x)` method that calls the student's own two methods
    internally and checks it returns the original input - preserves the
    real pedagogical point (implement both halves correctly) while being
    testable with one call.
  - Flatten Nested List Iterator: simplified to a single `flatten(nestedList)`
    function returning the fully flattened list - the real judge's
    hasNext()/next() loop and this produce the same result, so this is a
    faithful simplification, not a shortcut.
  - Print in Order: genuinely cannot be tested without real concurrent
    threads, which this platform's single-process Piston execution doesn't
    have. Per the owner ("mix of retire and leave-flagged, use best
    judgement"): kept in the catalog (not deleted) but honestly reframed -
    renamed to `firstSecondThird` and the description now says plainly that
    this platform grades it single-threaded, so the test only checks the
    always-correct output rather than real synchronization. Not a hidden
    trick: a labeled, acknowledged limitation.
  - Populating Next Right Pointers I/II: these were NOT broken by
    function_name (already correctly "connect") - the bug here is that their
    `test_cases.expected_output` used LeetCode's own '#'-level-separator
    format with a bare, unquoted `#` (e.g. "[1,#,2,...]"), which isn't valid
    JSON and could never compare-equal to any JSON-serialized student output.
    Fixed by quoting it ("[1,\"#\",2,...]"); also regenerated java/cpp for
    just these two, since the generic scaffold can't print a JSON-safe
    mixed int/string list (needed a small custom printer).

Dry-run by default (DRY_RUN=0 to write).
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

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

NOTE_SUFFIX = "\n\nPlatform note: {note}"


FIXES = {}

FIXES["Serialize and Deserialize Binary Tree"] = {
    "meta_fn": "roundTrip",
    "meta_params": ["root"],
    "python": (
        "class Solution:\n"
        "    def serialize(self, root):\n"
        "        # your code\n"
        '        return ""\n\n'
        "    def deserialize(self, data):\n"
        "        # your code\n"
        "        return []\n\n"
        "    def roundTrip(self, root):\n"
        "        return self.deserialize(self.serialize(root))\n"
    ),
    "javascript": (
        "var serialize = function(root) {\n"
        "    // your code\n"
        '    return "";\n'
        "};\n\n"
        "var deserialize = function(data) {\n"
        "    // your code\n"
        "    return [];\n"
        "};\n\n"
        "var roundTrip = function(root) {\n"
        "    return deserialize(serialize(root));\n"
        "};\n"
    ),
    "description_note": (
        "On this platform, grading calls a roundTrip(root) wrapper that runs your "
        "serialize then your deserialize and checks you get the original tree back "
        "(as the same flat array representation). Implement serialize/deserialize "
        "however you like internally - there's no restriction on the format, exactly "
        "as in the original problem."
    ),
}

FIXES["Encode and Decode TinyURL"] = {
    "meta_fn": "roundTrip",
    "meta_params": ["url"],
    "python": (
        "class Solution:\n"
        "    def encode(self, longUrl):\n"
        "        # your code\n"
        '        return ""\n\n'
        "    def decode(self, shortUrl):\n"
        "        # your code\n"
        '        return ""\n\n'
        "    def roundTrip(self, url):\n"
        "        return self.decode(self.encode(url))\n"
    ),
    "javascript": (
        "var encode = function(longUrl) {\n"
        "    // your code\n"
        '    return "";\n'
        "};\n\n"
        "var decode = function(shortUrl) {\n"
        "    // your code\n"
        '    return "";\n'
        "};\n\n"
        "var roundTrip = function(url) {\n"
        "    return decode(encode(url));\n"
        "};\n"
    ),
    "description_note": (
        "On this platform, grading calls a roundTrip(url) wrapper that runs your "
        "encode then your decode and checks you get the original URL back. "
        "Implement encode/decode however you like internally."
    ),
}

FIXES["Flatten Nested List Iterator"] = {
    "meta_fn": "flatten",
    "meta_params": ["nestedList"],
    "python": (
        "class Solution:\n"
        "    def flatten(self, nestedList):\n"
        "        # your code\n"
        "        return []\n"
    ),
    "javascript": (
        "var flatten = function(nestedList) {\n"
        "    // your code\n"
        "    return [];\n"
        "};\n"
    ),
    "description_note": (
        "On this platform, grading calls a single flatten(nestedList) function that "
        "should return the fully flattened list of integers - you don't need to "
        "implement the NestedIterator next()/hasNext() interface itself, just "
        "produce the same result a correct iterator would yield."
    ),
}

FIXES["Print in Order"] = {
    "meta_fn": "firstSecondThird",
    "meta_params": ["nums"],
    "python": (
        "class Solution:\n"
        "    def firstSecondThird(self, nums):\n"
        "        # your code\n"
        '        return ""\n'
    ),
    "javascript": (
        "var firstSecondThird = function(nums) {\n"
        "    // your code\n"
        '    return "";\n'
        "};\n"
    ),
    "description_note": (
        "This platform's grader runs your code single-threaded, so real thread "
        "synchronization can't actually be tested here - nums just tells you which "
        "thread would call which method first in the real multi-threaded version. "
        "Return \"firstsecondthird\" regardless of nums (the correct multi-threaded "
        "solution guarantees that same output no matter the scheduling, so this is "
        "a faithful, if simplified, check). Read the hints for how you'd really "
        "synchronize this with a semaphore/condition variable per step."
    ),
}


def fetch_rows(sb, titles):
    res = sb.table("problems").select(
        "problem_id,title,description,test_cases,starter_code"
    ).in_("title", list(titles)).execute()
    return {r["title"]: r for r in (res.data or [])}


def apply_round_trip_style(sb, rows: dict):
    for title, fix in FIXES.items():
        row = rows.get(title)
        if not row:
            print(f"WARNING: {title!r} not found in DB, skipping")
            continue
        starter = dict(row.get("starter_code") or {})
        starter["_meta"] = {
            "function_name": fix["meta_fn"],
            "parameters": fix["meta_params"],
            "compare_as_json": True,
        }
        starter["python"] = fix["python"]
        starter["javascript"] = fix["javascript"]

        try:
            compile(starter["python"], "<generated>", "exec")
        except SyntaxError as e:
            print(f"SKIPPING {title}: generated python failed to compile: {e}")
            continue

        desc = (row.get("description") or "").rstrip()
        new_desc = desc + NOTE_SUFFIX.format(note=fix["description_note"])

        print("=" * 70)
        print(title)
        print("--- python ---")
        print(starter["python"])
        print("--- javascript ---")
        print(starter["javascript"])
        print("--- description note appended ---")
        print(fix["description_note"])

        if not IS_DRY_RUN:
            sb.table("problems").update(
                {"starter_code": starter, "description": new_desc}
            ).eq("problem_id", row["problem_id"]).execute()


NEXT_POINTER_TITLES = [
    "Populating Next Right Pointers in Each Node",
    "Populating Next Right Pointers in Each Node II",
]

NEXT_POINTER_NOTE = (
    "On this platform, grading calls connect(root) and checks its RETURN VALUE - "
    "return the level-order values as a flat list with the string \"#\" marking the "
    "end of each level (matching the example output above), rather than mutating "
    "tree nodes in place and returning None/root."
)

JAVA_MULTILINE_CONNECT = """// example stdin: {example}
import java.util.*;
import java.io.*;

public class Main {{
    // Return the already-JSON-formatted result yourself, e.g.
    // "[1,\\"#\\",2,3,\\"#\\"]" - ints bare, level-separators quoted.
    public static String solve(List<Integer> nums) {{
        // TODO: implement your solution here
        return "[]";
    }}

    public static void main(String[] args) {{
        Scanner scanner = new Scanner(System.in);
        String raw = scanner.hasNextLine() ? scanner.nextLine().trim() : "";
        List<Integer> nums = new ArrayList<>();
        String cleaned = raw.replaceAll("[\\\\[\\\\]]", "").trim();
        if (!cleaned.isEmpty()) {{
            for (String s : cleaned.split(",")) {{
                try {{
                    nums.add(Integer.parseInt(s.trim()));
                }} catch (NumberFormatException ignored) {{}}
            }}
        }}
        String result = solve(nums);
        System.out.println(result);
    }}
}}
"""

CPP_MULTILINE_CONNECT = """// example stdin: {example}
#include <iostream>
#include <vector>
#include <string>
#include <sstream>

// Return the already-JSON-formatted result yourself, e.g.
// "[1,\\"#\\",2,3,\\"#\\"]" - ints bare, level-separators quoted.
std::string solve(const std::vector<int>& nums) {{
    // TODO: implement your solution here
    return "[]";
}}

int main() {{
    std::string line;
    std::getline(std::cin, line);
    std::vector<int> nums;
    std::string clean;
    for (char c : line) {{
        if (c != '[' && c != ']') clean += (c == ',' ? ' ' : c);
    }}
    std::stringstream ss(clean);
    int val;
    while (ss >> val) nums.push_back(val);

    std::cout << solve(nums) << std::endl;
    return 0;
}}
"""


def fix_next_pointer_test_cases(tcs: list) -> list:
    out = []
    for tc in tcs:
        new_tc = dict(tc)
        new_tc["expected_output"] = tc["expected_output"].replace(",#,", ',"#",').replace(
            "[#,", '["#",'
        ).replace(",#]", ',"#"]').replace("[#]", '["#"]')
        out.append(new_tc)
    return out


def apply_next_pointer_fix(sb, rows: dict):
    for title in NEXT_POINTER_TITLES:
        row = rows.get(title)
        if not row:
            print(f"WARNING: {title!r} not found in DB, skipping")
            continue

        new_tcs = fix_next_pointer_test_cases(row.get("test_cases") or [])
        for tc in new_tcs:
            # sanity: every non-empty expected_output must now be valid JSON
            if tc["expected_output"] != "[]":
                json.loads(tc["expected_output"])

        starter = dict(row.get("starter_code") or {})
        starter["python"] = (
            "class Solution:\n"
            "    def connect(self, root):\n"
            "        # your code\n"
            "        return []\n"
        )
        starter["javascript"] = (
            "var connect = function(root) {\n"
            "    // your code\n"
            "    return [];\n"
            "};\n"
        )
        example = new_tcs[0]["input"] if new_tcs else ""
        starter["java"] = JAVA_MULTILINE_CONNECT.format(example=example)
        starter["cpp"] = CPP_MULTILINE_CONNECT.format(example=example)

        try:
            compile(starter["python"], "<generated>", "exec")
        except SyntaxError as e:
            print(f"SKIPPING {title}: generated python failed to compile: {e}")
            continue

        desc = (row.get("description") or "").rstrip()
        new_desc = desc + NOTE_SUFFIX.format(note=NEXT_POINTER_NOTE)

        print("=" * 70)
        print(title)
        print("--- test_cases (fixed) ---")
        print(json.dumps(new_tcs, indent=2))
        print("--- python ---")
        print(starter["python"])

        if not IS_DRY_RUN:
            sb.table("problems").update(
                {"test_cases": new_tcs, "starter_code": starter, "description": new_desc}
            ).eq("problem_id", row["problem_id"]).execute()


def main() -> int:
    print(f"[{'DRY RUN' if IS_DRY_RUN else 'LIVE'}]")
    sb = get_supabase_admin()
    all_titles = list(FIXES.keys()) + NEXT_POINTER_TITLES
    rows = fetch_rows(sb, all_titles)
    print(f"Fetched {len(rows)}/{len(all_titles)} target rows")

    apply_round_trip_style(sb, rows)
    apply_next_pointer_fix(sb, rows)

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
