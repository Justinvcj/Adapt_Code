#!/usr/bin/env python3
"""Full live QA pass across the problem catalog (2026-12-09).

Submits every problem's own *unmodified default starter stub* in Python
against the real production API (not a mock, not a direct Piston call -
the actual POST /api/submit path end users hit), and records the verdict.

This cannot prove every problem is *solvable* (the stub is deliberately
wrong), but it is a strong, fully-automated signal of grading health for
every single row: a stub should always come back "wrong_answer" (ran fine,
produced the wrong thing) or, in rare coincidental cases, "accepted" (if a
default empty/zero/false stub happens to satisfy every test case). Anything
else - "runtime_error", "compile_error", or an HTTP-level failure - means
the harness can't even execute that problem's starter code, which is
exactly the class of bug this whole session has been hunting (NameError /
ReferenceError from a starter/grader mismatch, a bad function_name, non-JSON
test data, etc).

Requires API_BASE, QA_EMAIL, QA_PASSWORD env vars. Paces one submission
every ~3.2s to stay under the API's 20/minute rate limit (473 rows takes
about 25 minutes). Writes a full per-row JSON report plus a summary to
stdout.
"""
from __future__ import annotations

import json
import os
import re
import sys
import time
from pathlib import Path

import requests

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

API_BASE = os.environ["API_BASE"].rstrip("/")
QA_EMAIL = os.environ["QA_EMAIL"]
QA_PASSWORD = os.environ["QA_PASSWORD"]
LANGUAGE = os.environ.get("QA_LANGUAGE", "python")
DELAY = float(os.environ.get("QA_DELAY", "3.2"))
LIMIT = int(os.environ["QA_LIMIT"]) if os.environ.get("QA_LIMIT") else None
REPORT_PATH = Path(os.environ.get("QA_REPORT", str(HERE / "qa_report.json")))


def slugify(title: str) -> str:
    s = (title or "").strip().lower()
    s = re.sub(r"[^a-z0-9]+", "-", s)
    return s.strip("-")


def fetch_all_rows(sb) -> list:
    rows = []
    page = 500
    offset = 0
    while True:
        res = (
            sb.table("problems")
            .select("problem_id,title,starter_code")
            .order("title")
            .range(offset, offset + page - 1)
            .execute()
        )
        data = res.data or []
        rows.extend(data)
        if len(data) < page:
            break
        offset += page
    return rows


def main() -> int:
    sb = get_supabase_admin()
    rows = fetch_all_rows(sb)
    if LIMIT:
        rows = rows[:LIMIT]
    print(f"Loaded {len(rows)} problems from DB.")

    session = requests.Session()
    login_resp = session.post(
        f"{API_BASE}/api/auth/login",
        json={"email": QA_EMAIL, "password": QA_PASSWORD},
        timeout=20,
    )
    if login_resp.status_code != 200:
        print(f"LOGIN FAILED: {login_resp.status_code} {login_resp.text[:400]}")
        return 1
    # F-17 (2026-12-10): /api/submit now requires an X-CSRF-Token header
    # matching the adaptcode_csrf cookie on every state-changing request, or
    # the CSRF middleware 403s it outright before the route ever runs. The
    # token comes back in login's JSON body.
    csrf_token = login_resp.json().get("csrf_token")
    if not csrf_token:
        print("LOGIN OK but no csrf_token in response body — can't submit anything.")
        return 1
    session.headers["X-CSRF-Token"] = csrf_token
    print("Logged in OK.")

    results = []
    counts: dict = {}

    for i, row in enumerate(rows, 1):
        title = row["title"]
        slug = slugify(title)
        starter = row.get("starter_code") or {}
        code = starter.get(LANGUAGE)
        if not code:
            results.append({"title": title, "slug": slug, "error": f"no {LANGUAGE} starter_code"})
            counts["no_starter"] = counts.get("no_starter", 0) + 1
            continue

        try:
            resp = session.post(
                f"{API_BASE}/api/submit",
                json={
                    "problem_id": slug,
                    "code": code,
                    "language": LANGUAGE,
                    "compile_error_count": 0,
                    "time_on_task_seconds": 5,
                    "hint_used": False,
                    "attempt_count": 1,
                },
                timeout=30,
            )
        except Exception as exc:
            results.append({"title": title, "slug": slug, "error": f"request exception: {exc}"})
            counts["request_exception"] = counts.get("request_exception", 0) + 1
            time.sleep(DELAY)
            continue

        if resp.status_code != 200:
            results.append({
                "title": title, "slug": slug,
                "http_status": resp.status_code, "body": resp.text[:500],
            })
            counts[f"http_{resp.status_code}"] = counts.get(f"http_{resp.status_code}", 0) + 1
        else:
            data = resp.json()
            verdict = data.get("verdict", "unknown")
            results.append({
                "title": title, "slug": slug, "verdict": verdict,
                "passed": data.get("test_cases_passed"), "total": data.get("test_cases_total"),
            })
            counts[verdict] = counts.get(verdict, 0) + 1

        if i % 25 == 0 or i == len(rows):
            print(f"[{i}/{len(rows)}] running counts: {counts}")

        time.sleep(DELAY)

    REPORT_PATH.write_text(json.dumps(results, indent=2), encoding="utf-8")
    print(f"\nWrote full report to {REPORT_PATH}")
    print("\n=== FINAL COUNTS ===")
    print(json.dumps(counts, indent=2))

    healthy = {"wrong_answer", "accepted"}
    broken = [r for r in results if r.get("verdict") and r["verdict"] not in healthy]
    broken += [r for r in results if "error" in r or "http_status" in r]
    print(f"\n=== {len(broken)} ROWS NEEDING ATTENTION ===")
    for r in broken[:50]:
        print(json.dumps(r))
    if len(broken) > 50:
        print(f"... and {len(broken) - 50} more (see {REPORT_PATH})")

    return 0 if not broken else 1


if __name__ == "__main__":
    raise SystemExit(main())
