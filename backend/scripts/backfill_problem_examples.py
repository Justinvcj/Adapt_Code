"""Backfill `problems.examples` / `problems.constraints` and clean up
`problems.description` from the original scrape, problems_db/final_problems_db.json.

Root cause (docs/PROJECT_HISTORY.md "Dec 14 (description/constraints fix)"):
the original catalog ingestion only ever copied the scraper's flat
`description` string, silently dropping its separate `examples` and
`constraints` arrays -- so every problem's description read as intro text
followed by bare "Example 1:" / "Example 2:" / "Constraints:" headers with
nothing under them, and the frontend's Constraints section always rendered
empty. This matches 442 of 473 live rows exactly against the source file
(the other 31 are hand-authored "basic syntax" problems with no LeetCode
source and already-correct descriptions -- left untouched).

Usage:
    python backfill_problem_examples.py --dry-run   # print planned changes, write nothing
    python backfill_problem_examples.py              # apply via service-role client
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from dotenv import load_dotenv  # noqa: E402

load_dotenv()

from supabase import create_client  # noqa: E402

SOURCE_JSON = Path(__file__).resolve().parents[2] / "problems_db" / "final_problems_db.json"

_EXAMPLE_FIELD_RE = re.compile(
    r"^Input:\s*(?P<input>.*?)"
    r"(?:\nOutput:\s*(?P<output>.*?))?"
    r"(?:\nExplanation:\s*(?P<explanation>.*))?$",
    re.DOTALL,
)


def parse_example_text(example_text: str) -> Dict[str, str]:
    """Split a scraper `example_text` blob ("Input: ...\\nOutput: ...\\n
    Explanation: ...") into separate fields. Falls back to dumping the whole
    blob into `input` if the expected "Input:"/"Output:" labels aren't found,
    rather than guessing or dropping data."""
    m = _EXAMPLE_FIELD_RE.match(example_text.strip())
    if not m:
        return {"input": example_text.strip(), "output": "", "explanation": ""}
    return {
        "input": (m.group("input") or "").strip(),
        "output": (m.group("output") or "").strip(),
        "explanation": (m.group("explanation") or "").strip(),
    }


def clean_description(raw_description: str) -> str:
    """Strip the trailing bare "Example 1:" / "Example 2:" / "Constraints:"
    section-header run from the scraper's `description` field, keeping only
    the real intro prose that precedes it. Empty result is valid (some
    problems' raw description is *only* that header run, with no intro)."""
    cut = re.search(r"\n?Example 1:", raw_description)
    if not cut:
        return raw_description.strip()
    return raw_description[: cut.start()].strip()


def build_patch(item: Dict[str, Any]) -> Dict[str, Any]:
    examples = [parse_example_text(e["example_text"]) for e in item.get("examples", [])]
    constraints = list(item.get("constraints", []))
    description = clean_description(item.get("description", ""))
    return {"description": description, "examples": examples, "constraints": constraints}


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    source = json.loads(SOURCE_JSON.read_text(encoding="utf-8"))
    by_title = {item["title"]: item for item in source}

    url = os.environ["SUPABASE_URL"]
    key = os.environ["SUPABASE_SERVICE_KEY"]
    client = create_client(url, key)

    res = client.table("problems").select("problem_id,title,description").execute()
    rows = res.data or []
    print(f"Loaded {len(rows)} live rows, {len(source)} source rows.")

    matched = 0
    skipped = 0
    updated = 0
    errors: List[str] = []

    for row in rows:
        title = row["title"]
        item = by_title.get(title)
        if item is None:
            skipped += 1
            continue
        matched += 1
        patch = build_patch(item)

        if args.dry_run:
            if matched <= 3:
                print(f"\n--- {title} ---")
                print("description:", repr(patch["description"])[:200])
                print("examples:", json.dumps(patch["examples"], indent=2)[:500])
                print("constraints:", patch["constraints"])
            continue

        try:
            client.table("problems").update(patch).eq("problem_id", row["problem_id"]).execute()
            updated += 1
        except Exception as e:  # noqa: BLE001
            errors.append(f"{title}: {e}")

    print(f"\nmatched={matched} skipped(no-source-match)={skipped} updated={updated} errors={len(errors)}")
    for e in errors[:20]:
        print(" ERROR:", e)


if __name__ == "__main__":
    main()
